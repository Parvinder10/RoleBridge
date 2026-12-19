import io
import zipfile
from dataclasses import dataclass

import docx
from docx.document import Document as DocxDocument
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError


@dataclass
class ExtractedBlock:
    block_index: int
    block_type: str  # "page" | "paragraph" | "table"
    page_number: int | None
    raw_text: str
    char_start: int
    char_end: int


@dataclass
class ExtractionOutput:
    extractor_name: str
    extractor_version: str
    page_count: int | None
    blocks: list[ExtractedBlock]


class ExtractionFailure(Exception):
    """Safe, structured document extraction error."""

    def __init__(self, error_code: str, message: str) -> None:
        self.error_code = error_code
        self.message = message
        super().__init__(message)


def extract_pdf_bytes(raw_bytes: bytes) -> ExtractionOutput:
    """Extract text per page from PDF bytes, preserving 1-indexed page boundaries."""
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
    except (PdfReadError, ValueError, EOFError, IndexError, KeyError) as exc:
        raise ExtractionFailure("CORRUPT_DOCUMENT", "PDF could not be parsed.") from exc

    if reader.is_encrypted:
        raise ExtractionFailure("ENCRYPTED_DOCUMENT", "Encrypted PDFs cannot be extracted.")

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
                )
            )
            cursor = end + (1 if text else 0)
    except (PdfReadError, ValueError, EOFError, IndexError, KeyError, TypeError) as exc:
        raise ExtractionFailure("CORRUPT_DOCUMENT", "PDF page stream is malformed.") from exc

    if not any(b.raw_text for b in blocks):
        raise ExtractionFailure(
            "NO_EXTRACTABLE_TEXT",
            "No extractable text found in PDF (scanned or image-only document).",
        )

    import pypdf

    return ExtractionOutput(
        extractor_name="pypdf",
        extractor_version=getattr(pypdf, "__version__", "5.1.0"),
        page_count=total_pages,
        blocks=blocks,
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
    try:
        document = docx.Document(io.BytesIO(raw_bytes))
    except (zipfile.BadZipFile, KeyError, ValueError, EOFError) as exc:
        raise ExtractionFailure("CORRUPT_DOCUMENT", "DOCX could not be parsed.") from exc
    except Exception as exc:
        raise ExtractionFailure("CORRUPT_DOCUMENT", "DOCX container is malformed.") from exc

    blocks: list[ExtractedBlock] = []
    cursor = 0
    block_idx = 0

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
            )
        )
        block_idx += 1
        cursor = end + 1

    if not blocks:
        raise ExtractionFailure(
            "NO_EXTRACTABLE_TEXT",
            "No extractable text found in DOCX document.",
        )

    return ExtractionOutput(
        extractor_name="python-docx",
        extractor_version=getattr(docx, "__version__", "1.1.2"),
        page_count=None,
        blocks=blocks,
    )


def extract_resume_bytes(raw_bytes: bytes, file_type: str) -> ExtractionOutput:
    if file_type == "pdf":
        return extract_pdf_bytes(raw_bytes)
    if file_type == "docx":
        return extract_docx_bytes(raw_bytes)
    raise ExtractionFailure("UNSUPPORTED_FORMAT", "Unsupported resume format for extraction.")
