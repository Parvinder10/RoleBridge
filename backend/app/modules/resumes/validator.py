import hashlib
import os
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from fastapi import UploadFile, status

from app.core.errors import AppError

ALLOWED_EXTENSIONS = {".pdf", ".docx"}
ALLOWED_MIME_BY_EXT = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    },
}
_CHUNK_SIZE = 64 * 1024
_MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_MAX_DOCX_ENTRIES = 1000
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class ValidatedUpload:
    temp_path: Path
    sanitized_filename: str
    detected_file_type: str  # "pdf" | "docx"
    declared_mime_type: str
    file_size_bytes: int
    sha256_checksum: str


class UploadValidationError(AppError):
    """Structured validation error carrying a safe failure_reason_code."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(status_code=status_code, code=code, message=message)


def sanitize_display_filename(raw_filename: str | None) -> str:
    base = Path(raw_filename or "resume").name
    cleaned = _CONTROL_CHARS_RE.sub("", base).strip()
    if not cleaned:
        cleaned = "resume"
    return cleaned[:255]


def _validate_pdf_file(path: Path) -> None:
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(1024)
        if not (head.startswith(b"%PDF-1.") or head.startswith(b"%PDF-2.")):
            raise UploadValidationError(
                status.HTTP_400_BAD_REQUEST,
                "INVALID_PDF_SIGNATURE",
                "File does not have a valid PDF signature.",
            )

        tail_len = min(size, 4096)
        f.seek(max(0, size - tail_len))
        tail = f.read(tail_len)
        if b"%%EOF" not in tail:
            raise UploadValidationError(
                status.HTTP_400_BAD_REQUEST,
                "MALFORMED_PDF",
                "PDF file is malformed or truncated (missing EOF marker).",
            )

        f.seek(0)
        full_bytes = f.read()
        if b"/Encrypt" in full_bytes:
            raise UploadValidationError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "ENCRYPTED_PDF_UNSUPPORTED",
                "Encrypted or password-protected PDF files are not supported.",
            )
        if b"obj" not in full_bytes or b"endobj" not in full_bytes:
            raise UploadValidationError(
                status.HTTP_400_BAD_REQUEST,
                "MALFORMED_PDF",
                "PDF file lacks valid object structure.",
            )


def _validate_docx_file(path: Path) -> None:
    with path.open("rb") as f:
        magic = f.read(4)
        if magic != b"PK\x03\x04":
            raise UploadValidationError(
                status.HTTP_400_BAD_REQUEST,
                "INVALID_DOCX_SIGNATURE",
                "File does not have a valid DOCX container signature.",
            )

    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_DOCX_ENTRIES:
                raise UploadValidationError(
                    status.HTTP_400_BAD_REQUEST,
                    "MALFORMED_DOCX",
                    "DOCX archive contains too many entries.",
                )

            total_uncompressed = 0
            names: set[str] = set()
            for info in infos:
                if info.filename.startswith("/") or ".." in Path(info.filename).parts:
                    raise UploadValidationError(
                        status.HTTP_400_BAD_REQUEST,
                        "UNSAFE_DOCX_ARCHIVE",
                        "DOCX archive contains unsafe entry paths.",
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise UploadValidationError(
                        status.HTTP_400_BAD_REQUEST,
                        "DOCX_DECOMPRESSION_LIMIT",
                        "DOCX uncompressed content exceeds safety limits.",
                    )
                names.add(info.filename)

            if "EncryptionInfo" in names or "EncryptedPackage" in names:
                raise UploadValidationError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "ENCRYPTED_DOCX_UNSUPPORTED",
                    "Encrypted or password-protected DOCX files are not supported.",
                )

            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise UploadValidationError(
                    status.HTTP_400_BAD_REQUEST,
                    "MACRO_DOCX_UNSUPPORTED",
                    "Macro-enabled Word documents are not permitted.",
                )

            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise UploadValidationError(
                    status.HTTP_400_BAD_REQUEST,
                    "MALFORMED_DOCX",
                    "DOCX archive is missing required document structure.",
                )

            for xml_name in ("[Content_Types].xml", "word/document.xml"):
                raw_xml = zf.read(xml_name)
                if b"<!DOCTYPE" in raw_xml or b"<!ENTITY" in raw_xml:
                    raise UploadValidationError(
                        status.HTTP_400_BAD_REQUEST,
                        "UNSAFE_DOCX_XML",
                        "DOCX XML contains disallowed entity declarations.",
                    )
                try:
                    ET.fromstring(raw_xml)
                except ET.ParseError as exc:
                    raise UploadValidationError(
                        status.HTTP_400_BAD_REQUEST,
                        "MALFORMED_DOCX",
                        "DOCX contains malformed XML content.",
                    ) from exc
    except zipfile.BadZipFile as exc:
        raise UploadValidationError(
            status.HTTP_400_BAD_REQUEST,
            "MALFORMED_DOCX",
            "File is not a valid DOCX ZIP container.",
        ) from exc


async def stream_and_validate_upload(upload: UploadFile, *, max_bytes: int) -> ValidatedUpload:
    """Stream upload to temp file, enforcing size limit during streaming and validating content."""
    sanitized_name = sanitize_display_filename(upload.filename)
    ext = Path(sanitized_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            status.HTTP_400_BAD_REQUEST,
            "UNSUPPORTED_FILE_EXTENSION",
            "Only PDF and DOCX files are supported.",
        )

    declared_mime = (upload.content_type or "").lower().strip()
    if declared_mime not in ALLOWED_MIME_BY_EXT[ext]:
        raise UploadValidationError(
            status.HTTP_400_BAD_REQUEST,
            "UNSUPPORTED_MIME_TYPE",
            "Declared file MIME type does not match supported PDF or DOCX formats.",
        )

    tmp_fd, tmp_name = tempfile.mkstemp(prefix="rb_upload_", suffix=ext)
    os.close(tmp_fd)
    temp_path = Path(tmp_name)

    hasher = hashlib.sha256()
    total_bytes = 0

    try:
        with temp_path.open("wb") as out:
            while True:
                chunk = await upload.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise UploadValidationError(
                        status.HTTP_413_CONTENT_TOO_LARGE,
                        "FILE_TOO_LARGE",
                        f"File exceeds maximum allowed size of {max_bytes} bytes.",
                    )
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0:
            raise UploadValidationError(
                status.HTTP_400_BAD_REQUEST,
                "EMPTY_FILE",
                "Uploaded file is empty.",
            )

        if ext == ".pdf":
            _validate_pdf_file(temp_path)
            detected_type = "pdf"
        else:
            _validate_docx_file(temp_path)
            detected_type = "docx"

        return ValidatedUpload(
            temp_path=temp_path,
            sanitized_filename=sanitized_name,
            detected_file_type=detected_type,
            declared_mime_type=declared_mime,
            file_size_bytes=total_bytes,
            sha256_checksum=hasher.hexdigest(),
        )
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise
