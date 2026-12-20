import csv
import hashlib
import json
import re
import tempfile
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl
import xlrd
from fastapi import UploadFile, status

from app.core.errors import AppError
from app.modules.extraction.extractor import (
    ExtractionFailure,
    extract_docx_bytes,
    extract_pdf_bytes,
)
from app.modules.profiles.extractor import extract_structured_profile
from app.modules.resumes.validator import sanitize_display_filename

ALLOWED_INGESTION_FORMATS = frozenset({"csv", "xlsx", "xls", "tsv", "json", "jsonl", "pdf", "docx"})
_CHUNK_SIZE = 64 * 1024

_COLUMN_SYNONYMS: dict[str, str] = {
    "id": "external_key",
    "external_id": "external_key",
    "external_key": "external_key",
    "candidate_id": "external_key",
    "ref": "external_key",
    "name": "full_name",
    "full_name": "full_name",
    "candidate_name": "full_name",
    "applicant_name": "full_name",
    "email": "email",
    "email_address": "email",
    "e-mail": "email",
    "mail": "email",
    "title": "current_title",
    "current_title": "current_title",
    "job_title": "current_title",
    "role": "current_title",
    "position": "current_title",
    "employer": "employer",
    "company": "employer",
    "current_company": "employer",
    "organization": "employer",
    "location": "location",
    "city": "location",
    "region": "location",
    "years_experience": "years_experience",
    "years": "years_experience",
    "experience_years": "years_experience",
    "yoe": "years_experience",
    "experience": "years_experience",
    "skills": "skills",
    "skill_list": "skills",
    "technical_skills": "skills",
    "tech_stack": "skills",
    "qualifications": "qualifications",
    "education": "qualifications",
    "degree": "qualifications",
    "degrees": "qualifications",
    "certifications": "certifications",
    "certs": "certifications",
    "projects": "projects",
    "availability_date": "availability_date",
    "available_from": "availability_date",
    "start_date": "availability_date",
    "status": "record_status",
    "record_status": "record_status",
}


class IngestionParseError(AppError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(status_code=status_code, code=code, message=message)


@dataclass(frozen=True)
class ValidatedDatasetUpload:
    temp_path: Path
    original_filename: str
    file_format: str
    file_size_bytes: int
    sha256_checksum: str


def _normalize_ext(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext == "ndjson":
        return "jsonl"
    if ext not in ALLOWED_INGESTION_FORMATS:
        raise IngestionParseError(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "UNSUPPORTED_FILE_FORMAT",
            "Supported ingestion formats are CSV, TSV, XLSX, XLS, JSON, JSONL/NDJSON, PDF, DOCX.",
        )
    return ext


def detect_text_encoding(path: Path) -> str:
    with path.open("rb") as f:
        sample = f.read(65536)
    if b"\x00" in sample:
        raise IngestionParseError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "BINARY_DATA_IN_TEXT_FILE",
            "File contains null bytes and cannot be parsed as structured text.",
        )
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            sample.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    raise IngestionParseError(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "UNSUPPORTED_ENCODING",
        "Could not decode text file with UTF-8, Windows-1252, or Latin-1.",
    )


def _validate_structure_before_store(path: Path, fmt: str) -> None:
    size = path.stat().st_size
    if size == 0:
        raise IngestionParseError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "EMPTY_FILE",
            "Uploaded file is empty.",
        )

    if fmt in {"csv", "tsv"}:
        detect_text_encoding(path)
    elif fmt == "xlsx":
        if not zipfile.is_zipfile(path):
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "MALFORMED_XLSX",
                "XLSX file is not a valid OpenXML workbook archive.",
            )
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MACRO_ENABLED_WORKBOOK_REJECTED",
                    "Macro-enabled workbooks are not permitted.",
                )
        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            wb.close()
        except Exception as exc:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "MALFORMED_XLSX",
                "XLSX workbook is corrupted or unreadable.",
            ) from exc
    elif fmt == "xls":
        with path.open("rb") as f:
            sig = f.read(8)
        if sig != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "INVALID_XLS_SIGNATURE",
                "File does not have a valid legacy Excel (.xls) binary signature.",
            )
        try:
            wb = xlrd.open_workbook(filename=str(path), on_demand=True)
            wb.release_resources()
        except Exception as exc:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "MALFORMED_XLS",
                "Legacy XLS workbook is corrupted or encrypted.",
            ) from exc
    elif fmt == "json":
        enc = detect_text_encoding(path)
        try:
            with path.open("r", encoding=enc) as f:
                data = json.load(f)
            if isinstance(data, dict):
                if not any(
                    isinstance(data.get(k), list) for k in ("records", "data", "items", "rows")
                ):
                    raise IngestionParseError(
                        status.HTTP_422_UNPROCESSABLE_CONTENT,
                        "INVALID_JSON_SHAPE",
                        "JSON object must contain a 'records', 'data', 'items', or 'rows' array.",
                    )
            elif not isinstance(data, list):
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "INVALID_JSON_SHAPE",
                    "JSON dataset must be a list of objects.",
                )
        except json.JSONDecodeError as exc:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "MALFORMED_JSON",
                "JSON file is syntactically invalid.",
            ) from exc
    elif fmt == "jsonl":
        enc = detect_text_encoding(path)
        has_line = False
        with path.open("r", encoding=enc) as f:
            for line in f:
                if line.strip():
                    has_line = True
                    break
        if not has_line:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "EMPTY_JSONL",
                "JSONL file contains no non-empty records.",
            )
    elif fmt == "pdf":
        raw = path.read_bytes()
        try:
            extract_pdf_bytes(raw)
        except ExtractionFailure as exc:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                exc.error_code,
                exc.message,
            ) from exc
    elif fmt == "docx":
        raw = path.read_bytes()
        try:
            extract_docx_bytes(raw)
        except ExtractionFailure as exc:
            raise IngestionParseError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                exc.error_code,
                exc.message,
            ) from exc


async def stream_and_validate_dataset_upload(
    upload: UploadFile,
    *,
    max_bytes: int,
) -> ValidatedDatasetUpload:
    safe_name = sanitize_display_filename(upload.filename or "dataset.csv")
    fmt = _normalize_ext(safe_name)

    hasher = hashlib.sha256()
    total_bytes = 0
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{fmt}")
    tmp_path = Path(tmp.name)

    try:
        while True:
            chunk = await upload.read(_CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise IngestionParseError(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    "DATASET_TOO_LARGE",
                    f"Uploaded file exceeds the {max_bytes} byte limit.",
                )
            hasher.update(chunk)
            tmp.write(chunk)
        tmp.close()

        _validate_structure_before_store(tmp_path, fmt)
        return ValidatedDatasetUpload(
            temp_path=tmp_path,
            original_filename=safe_name,
            file_format=fmt,
            file_size_bytes=total_bytes,
            sha256_checksum=hasher.hexdigest(),
        )
    except Exception:
        tmp.close()
        tmp_path.unlink(missing_ok=True)
        raise


def suggest_column_mapping(headers: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    used_targets: set[str] = set()
    for header in headers:
        norm = re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")
        target = _COLUMN_SYNONYMS.get(norm)
        if target and target not in used_targets:
            mapping[header] = target
            used_targets.add(target)
    return mapping


def _extract_document_rows(path: Path, fmt: str) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    out = extract_pdf_bytes(raw) if fmt == "pdf" else extract_docx_bytes(raw)
    blocks_input = [(str(i), b.raw_text) for i, b in enumerate(out.blocks)]
    profile = extract_structured_profile(blocks_input, taxonomy_names=[], taxonomy_aliases={})

    full_text = "\n".join(b.raw_text for b in out.blocks if b.raw_text)
    first_line = next((ln.strip() for ln in full_text.splitlines() if ln.strip()), path.stem)
    name_guess = re.sub(r"[^A-Za-z0-9 .'-]", "", first_line)[:80].strip() or path.stem
    email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", full_text)

    skills = sorted({s.normalized_name for s in profile.skills})
    qualifications = [
        e.title or e.organization or e.source_snippet[:80]
        for e in profile.entries
        if e.entry_type == "education"
    ]
    certs = [
        e.title or e.source_snippet[:80] for e in profile.entries if e.entry_type == "certification"
    ]
    projects = [
        e.title or e.source_snippet[:80] for e in profile.entries if e.entry_type == "project"
    ]
    exp_entries = [e for e in profile.entries if e.entry_type == "experience"]
    current_title = exp_entries[0].title if exp_entries else None
    employer = exp_entries[0].organization if exp_entries else None

    return [
        {
            "external_key": f"doc-{hashlib.sha256(raw).hexdigest()[:16]}",
            "full_name": name_guess,
            "email": email_match.group(0) if email_match else "",
            "current_title": current_title or "",
            "employer": employer or "",
            "skills": "; ".join(skills),
            "qualifications": "; ".join(qualifications),
            "certifications": "; ".join(certs),
            "projects": "; ".join(projects),
            "raw_excerpt": full_text[:500],
        }
    ]


def inspect_dataset_file(
    path: Path,
    *,
    fmt: str,
    sheet_name: str | None = None,
    preview_limit: int = 25,
) -> dict[str, Any]:
    encoding: str | None = None
    available_sheets: list[str] = []
    selected_sheet = sheet_name
    headers: list[str] = []
    preview_rows: list[dict[str, Any]] = []
    estimated_rows = 0

    if fmt in {"csv", "tsv"}:
        encoding = detect_text_encoding(path)
        delimiter = "\t" if fmt == "tsv" else ","
        with path.open("r", encoding=encoding, newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            try:
                raw_header = next(reader)
            except StopIteration as exc:
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "Tabular file has no header row.",
                ) from exc
            headers = [str(h).strip() for h in raw_header]
            if not any(headers):
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "Header row contains only empty column names.",
                )
            for row in reader:
                estimated_rows += 1
                if len(preview_rows) < preview_limit:
                    preview_rows.append(
                        {
                            headers[i]: (row[i] if i < len(row) else "")
                            for i in range(len(headers))
                            if headers[i]
                        }
                    )

    elif fmt == "xlsx":
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            available_sheets = list(wb.sheetnames)
            if not available_sheets:
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT, "EMPTY_WORKBOOK", "No sheets found."
                )
            selected_sheet = (
                sheet_name if sheet_name and sheet_name in available_sheets else available_sheets[0]
            )
            ws = wb[selected_sheet]
            rows_iter = ws.iter_rows(values_only=True)
            try:
                raw_header = next(rows_iter)
            except StopIteration as exc:
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "Selected XLSX sheet has no header row.",
                ) from exc
            headers = [str(c).strip() if c is not None else "" for c in raw_header]
            if not any(headers):
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "XLSX sheet header row is empty.",
                )
            for row in rows_iter:
                if row is None or all(v is None or str(v).strip() == "" for v in row):
                    continue
                estimated_rows += 1
                if len(preview_rows) < preview_limit:
                    preview_rows.append(
                        {
                            headers[i]: (row[i] if i < len(row) else "")
                            for i in range(len(headers))
                            if headers[i]
                        }
                    )
        finally:
            wb.close()

    elif fmt == "xls":
        wb = xlrd.open_workbook(filename=str(path), on_demand=True)
        try:
            available_sheets = list(wb.sheet_names())
            selected_sheet = (
                sheet_name if sheet_name and sheet_name in available_sheets else available_sheets[0]
            )
            sh = wb.sheet_by_name(selected_sheet)
            if sh.nrows < 1:
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "Selected XLS sheet has no header row.",
                )
            headers = [str(sh.cell_value(0, c)).strip() for c in range(sh.ncols)]
            if not any(headers):
                raise IngestionParseError(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "MISSING_HEADERS",
                    "XLS header row is empty.",
                )
            for r in range(1, sh.nrows):
                vals = [sh.cell_value(r, c) for c in range(sh.ncols)]
                if all(v is None or str(v).strip() == "" for v in vals):
                    continue
                estimated_rows += 1
                if len(preview_rows) < preview_limit:
                    preview_rows.append(
                        {headers[i]: vals[i] for i in range(len(headers)) if headers[i]}
                    )
        finally:
            wb.release_resources()

    elif fmt == "json":
        encoding = detect_text_encoding(path)
        with path.open("r", encoding=encoding) as f:
            raw_json = json.load(f)
        rows = (
            raw_json
            if isinstance(raw_json, list)
            else next(
                raw_json[k]
                for k in ("records", "data", "items", "rows")
                if isinstance(raw_json.get(k), list)
            )
        )
        estimated_rows = len(rows)
        header_set: list[str] = []
        seen_h: set[str] = set()
        for item in rows[:preview_limit]:
            if isinstance(item, dict):
                for k in item.keys():
                    if k not in seen_h:
                        seen_h.add(k)
                        header_set.append(str(k))
                preview_rows.append({str(k): v for k, v in item.items()})
        headers = header_set

    elif fmt == "jsonl":
        encoding = detect_text_encoding(path)
        header_set = []
        seen_h = set()
        with path.open("r", encoding=encoding) as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                estimated_rows += 1
                if len(preview_rows) < preview_limit:
                    try:
                        obj = json.loads(s)
                        if isinstance(obj, dict):
                            for k in obj.keys():
                                if k not in seen_h:
                                    seen_h.add(k)
                                    header_set.append(str(k))
                            preview_rows.append({str(k): v for k, v in obj.items()})
                    except json.JSONDecodeError:
                        preview_rows.append({"_parse_error": s[:120]})
        headers = header_set

    elif fmt in {"pdf", "docx"}:
        doc_rows = _extract_document_rows(path, fmt)
        headers = list(doc_rows[0].keys())
        preview_rows = doc_rows
        estimated_rows = len(doc_rows)

    return {
        "detected_encoding": encoding,
        "available_sheets": available_sheets,
        "sheet_name": selected_sheet,
        "headers": [h for h in headers if h],
        "suggested_mapping": suggest_column_mapping([h for h in headers if h]),
        "preview_rows": preview_rows,
        "estimated_total_rows": estimated_rows,
    }


def iter_dataset_rows(
    path: Path,
    *,
    fmt: str,
    encoding: str | None = None,
    sheet_name: str | None = None,
) -> Iterator[tuple[int, dict[str, Any] | None, str | None]]:
    """Stream (row_number, row_dict, parse_error) without loading full files into RAM."""
    if fmt in {"csv", "tsv"}:
        enc = encoding or detect_text_encoding(path)
        delimiter = "\t" if fmt == "tsv" else ","
        with path.open("r", encoding=enc, newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            raw_header = next(reader, None)
            if not raw_header:
                return
            headers = [str(h).strip() for h in raw_header]
            for idx, row in enumerate(reader, start=1):
                row_dict = {
                    headers[i]: (row[i] if i < len(row) else "")
                    for i in range(len(headers))
                    if headers[i]
                }
                yield idx, row_dict, None

    elif fmt == "xlsx":
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            target = sheet_name if sheet_name and sheet_name in wb.sheetnames else wb.sheetnames[0]
            ws = wb[target]
            rows_iter = ws.iter_rows(values_only=True)
            raw_header = next(rows_iter, None)
            if not raw_header:
                return
            headers = [str(c).strip() if c is not None else "" for c in raw_header]
            row_num = 0
            for row in rows_iter:
                if row is None or all(v is None or str(v).strip() == "" for v in row):
                    continue
                row_num += 1
                row_dict = {
                    headers[i]: (row[i] if i < len(row) else "")
                    for i in range(len(headers))
                    if headers[i]
                }
                yield row_num, row_dict, None
        finally:
            wb.close()

    elif fmt == "xls":
        wb = xlrd.open_workbook(filename=str(path), on_demand=True)
        try:
            target = (
                sheet_name if sheet_name and sheet_name in wb.sheet_names() else wb.sheet_names()[0]
            )
            sh = wb.sheet_by_name(target)
            if sh.nrows < 1:
                return
            headers = [str(sh.cell_value(0, c)).strip() for c in range(sh.ncols)]
            row_num = 0
            for r in range(1, sh.nrows):
                vals = [sh.cell_value(r, c) for c in range(sh.ncols)]
                if all(v is None or str(v).strip() == "" for v in vals):
                    continue
                row_num += 1
                row_dict = {headers[i]: vals[i] for i in range(len(headers)) if headers[i]}
                yield row_num, row_dict, None
        finally:
            wb.release_resources()

    elif fmt == "json":
        enc = encoding or detect_text_encoding(path)
        with path.open("r", encoding=enc) as f:
            raw_json = json.load(f)
        rows = (
            raw_json
            if isinstance(raw_json, list)
            else next(
                raw_json[k]
                for k in ("records", "data", "items", "rows")
                if isinstance(raw_json.get(k), list)
            )
        )
        for idx, item in enumerate(rows, start=1):
            if not isinstance(item, dict):
                yield idx, None, "JSON element is not an object."
            else:
                yield idx, {str(k): v for k, v in item.items()}, None

    elif fmt == "jsonl":
        enc = encoding or detect_text_encoding(path)
        row_num = 0
        with path.open("r", encoding=enc) as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                row_num += 1
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError as exc:
                    yield row_num, None, f"Malformed JSON line: {exc.msg}"
                    continue
                if not isinstance(obj, dict):
                    yield row_num, None, "JSONL line is not a JSON object."
                else:
                    yield row_num, {str(k): v for k, v in obj.items()}, None

    elif fmt in {"pdf", "docx"}:
        for idx, item in enumerate(_extract_document_rows(path, fmt), start=1):
            yield idx, item, None
