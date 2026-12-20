import io
import re
import zipfile
from dataclasses import dataclass, field

import docx
from docx.document import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.modules.extraction.ocr import OcrProvider, OcrUnavailableError, get_ocr_provider

_SECTION_HINT_RE = re.compile(
    r"^(work\s+experience|professional\s+experience|experience|employment(?:\s+history)?|"
    r"education|academic\s+background|academics|qualifications|"
    r"certifications?|licenses?(?:\s*&\s*certifications?)?|skills|technical\s+skills|projects)\b",
    re.IGNORECASE,
)


def _detect_section_hint(text: str) -> str | None:
    for line in text.splitlines():
        m = _SECTION_HINT_RE.match(line.strip())
        if m:
            hdr = m.group(1).lower()
            if "experience" in hdr or "employment" in hdr:
                return "experience"
            if "education" in hdr or "academic" in hdr or "qualification" in hdr:
                return "education"
            if "certif" in hdr or "licens" in hdr:
                return "certification"
            if "skill" in hdr:
                return "skills"
            if "project" in hdr:
                return "projects"
    return None


@dataclass
class ExtractedBlock:
    block_index: int
    block_type: str  # "page" | "paragraph" | "table"
    page_number: int | None
    raw_text: str
    char_start: int
    char_end: int
    extraction_method: str = "pdf_text"
    confidence: float = 0.95
    section_hint: str | None = None


@dataclass
class ExtractionOutput:
    extractor_name: str
    extractor_version: str
    page_count: int | None
    blocks: list[ExtractedBlock]
    extraction_method: str = "pdf_text"
    confidence: float = 0.95
    quality_flags: list[str] = field(default_factory=list)
    diagnostics: dict[str, object] = field(default_factory=dict)


class ExtractionFailure(Exception):
    """Safe, structured document extraction error."""

    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        quality_flags: list[str] | None = None,
        diagnostics: dict[str, object] | None = None,
    ) -> None:
        self.error_code = error_code
        self.message = message
        self.quality_flags = quality_flags or []
        self.diagnostics = diagnostics or {}
        super().__init__(message)


def extract_pdf_bytes(
    raw_bytes: bytes,
    *,
    ocr_provider: OcrProvider | None = None,
) -> ExtractionOutput:
    """Extract text per page from PDF bytes with 1-indexed pages and OCR fallback."""
    if not raw_bytes:
        raise ExtractionFailure(
            "EMPTY_DOCUMENT",
            "PDF file is empty.",
            quality_flags=["EMPTY_DOCUMENT"],
            diagnostics={"file_type": "pdf", "byte_size": 0},
        )

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except (PdfReadError, ValueError, EOFError, IndexError, KeyError) as exc:
        raise ExtractionFailure(
            "CORRUPT_DOCUMENT",
            "PDF could not be parsed.",
            quality_flags=["CORRUPT_DOCUMENT"],
        ) from exc

    if reader.is_encrypted:
        raise ExtractionFailure(
            "ENCRYPTED_DOCUMENT",
            "Encrypted PDFs cannot be extracted.",
            quality_flags=["ENCRYPTED_DOCUMENT"],
        )

    blocks: list[ExtractedBlock] = []
    cursor = 0
    try:
        total_pages = len(reader.pages)
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            start = cursor
            end = start + len(text)
            blocks.append(
                ExtractedBlock(
                    block_index=idx - 1,
                    block_type="page",
                    page_number=idx,
                    raw_text=text,
                    char_start=start,
                    char_end=end,
                    extraction_method="pdf_text",
                    confidence=0.95 if text else 0.0,
                    section_hint=_detect_section_hint(text) if text else None,
                )
            )
            cursor = end + (1 if text else 0)
    except (PdfReadError, ValueError, EOFError, IndexError, KeyError, TypeError) as exc:
        raise ExtractionFailure(
            "CORRUPT_DOCUMENT",
            "PDF page stream is malformed.",
            quality_flags=["CORRUPT_DOCUMENT"],
        ) from exc

    import pypdf

    pypdf_ver = getattr(pypdf, "__version__", "5.1.0")

    if not any(b.raw_text for b in blocks):
        provider = ocr_provider if ocr_provider is not None else get_ocr_provider()
        if provider.is_available():
            try:
                ocr_pages = provider.extract_pdf_pages(raw_bytes)
            except OcrUnavailableError:
                ocr_pages = []
            ocr_blocks: list[ExtractedBlock] = []
            ocr_cursor = 0
            for op in ocr_pages:
                start = ocr_cursor
                end = start + len(op.text)
                ocr_blocks.append(
                    ExtractedBlock(
                        block_index=op.page_number - 1,
                        block_type="page",
                        page_number=op.page_number,
                        raw_text=op.text,
                        char_start=start,
                        char_end=end,
                        extraction_method="ocr",
                        confidence=op.confidence,
                        section_hint=_detect_section_hint(op.text) if op.text else None,
                    )
                )
                ocr_cursor = end + (1 if op.text else 0)

            if any(b.raw_text for b in ocr_blocks):
                confs = [b.confidence for b in ocr_blocks if b.raw_text]
                avg_conf = round(sum(confs) / len(confs), 3) if confs else 0.0
                flags = ["OCR_FALLBACK"]
                if avg_conf < 0.75:
                    flags.append("LOW_CONFIDENCE")
                return ExtractionOutput(
                    extractor_name=f"pypdf+{provider.provider_name}",
                    extractor_version=f"{pypdf_ver}/{provider.provider_version}",
                    page_count=total_pages,
                    blocks=ocr_blocks,
                    extraction_method="ocr",
                    confidence=avg_conf,
                    quality_flags=flags,
                    diagnostics={
                        "file_type": "pdf",
                        "total_pages": total_pages,
                        "non_empty_pages": sum(1 for b in ocr_blocks if b.raw_text),
                        "ocr_used": True,
                        "ocr_provider": provider.provider_name,
                    },
                )

        raise ExtractionFailure(
            "NO_EXTRACTABLE_TEXT",
            "No extractable text found in PDF (scanned or image-only document).",
            quality_flags=["OCR_REQUIRED", "NO_EXTRACTABLE_TEXT"],
            diagnostics={
                "file_type": "pdf",
                "total_pages": total_pages,
                "ocr_required": True,
                "ocr_available": provider.is_available(),
            },
        )

    non_empty_pages = sum(1 for b in blocks if b.raw_text)
    empty_pages = total_pages - non_empty_pages
    flags: list[str] = []
    conf = 0.95
    if empty_pages > 0:
        flags.append("PARTIAL_EMPTY_PAGES")
        conf = round(max(0.55, 0.95 * (non_empty_pages / max(1, total_pages))), 3)

    return ExtractionOutput(
        extractor_name="pypdf",
        extractor_version=pypdf_ver,
        page_count=total_pages,
        blocks=blocks,
        extraction_method="pdf_text",
        confidence=conf,
        quality_flags=flags,
        diagnostics={
            "file_type": "pdf",
            "total_pages": total_pages,
            "non_empty_pages": non_empty_pages,
            "empty_pages": empty_pages,
            "ocr_used": False,
        },
    )


def _iter_docx_blocks(document: DocxDocument):
    body = document.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)
        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


def extract_docx_bytes(raw_bytes: bytes) -> ExtractionOutput:
    """Extract paragraphs and tables in document order without inventing page numbers."""
    if not raw_bytes:
        raise ExtractionFailure(
            "EMPTY_DOCUMENT",
            "DOCX file is empty.",
            quality_flags=["EMPTY_DOCUMENT"],
            diagnostics={"file_type": "docx", "byte_size": 0},
        )
    try:
        document = docx.Document(io.BytesIO(raw_bytes))
    except (zipfile.BadZipFile, KeyError, ValueError, EOFError) as exc:
        raise ExtractionFailure(
            "CORRUPT_DOCUMENT",
            "DOCX could not be parsed.",
            quality_flags=["CORRUPT_DOCUMENT"],
        ) from exc
    except Exception as exc:
        raise ExtractionFailure(
            "CORRUPT_DOCUMENT",
            "DOCX container is malformed.",
            quality_flags=["CORRUPT_DOCUMENT"],
        ) from exc

    blocks: list[ExtractedBlock] = []
    cursor = 0
    block_idx = 0
    last_section: str | None = None

    for item in _iter_docx_blocks(document):
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if not text:
                continue
            btype = "paragraph"
        else:
            row_lines = []
            for row in item.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    row_lines.append(" | ".join(cells))
            text = "\n".join(row_lines).strip()
            if not text:
                continue
            btype = "table"

        detected = _detect_section_hint(text)
        if detected:
            last_section = detected

        start = cursor
        end = start + len(text)
        blocks.append(
            ExtractedBlock(
                block_index=block_idx,
                block_type=btype,
                page_number=None,
                raw_text=text,
                char_start=start,
                char_end=end,
                extraction_method="docx_xml",
                confidence=0.96,
                section_hint=detected or last_section,
            )
        )
        block_idx += 1
        cursor = end + 1

    if not blocks:
        raise ExtractionFailure(
            "NO_EXTRACTABLE_TEXT",
            "No extractable text found in DOCX document.",
            quality_flags=["NO_EXTRACTABLE_TEXT"],
            diagnostics={"file_type": "docx", "block_count": 0},
        )

    return ExtractionOutput(
        extractor_name="python-docx",
        extractor_version=getattr(docx, "__version__", "1.1.2"),
        page_count=None,
        blocks=blocks,
        extraction_method="docx_xml",
        confidence=0.96,
        quality_flags=[],
        diagnostics={
            "file_type": "docx",
            "paragraph_count": sum(1 for b in blocks if b.block_type == "paragraph"),
            "table_count": sum(1 for b in blocks if b.block_type == "table"),
        },
    )


def extract_resume_bytes(
    raw_bytes: bytes,
    file_type: str,
    *,
    ocr_provider: OcrProvider | None = None,
) -> ExtractionOutput:
    if file_type == "pdf":
        return extract_pdf_bytes(raw_bytes, ocr_provider=ocr_provider)
    if file_type == "docx":
        return extract_docx_bytes(raw_bytes)
    raise ExtractionFailure(
        "UNSUPPORTED_FORMAT",
        "Unsupported resume format for extraction.",
        quality_flags=["UNSUPPORTED_FORMAT"],
    )
