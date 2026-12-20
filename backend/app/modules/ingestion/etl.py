import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.jobs import SkillTaxonomy
from app.modules.profiles.extractor import CONTROLLED_SKILL_ALIASES

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_ALLOWED_STATUSES = frozenset({"ACTIVE", "NEEDS_REVIEW", "INCOMPLETE", "CONFLICT", "ARCHIVED"})
_SENIOR_TITLE_RE = re.compile(r"\b(senior|sr\.?|staff|principal|director|vp|lead)\b", re.I)


def build_skill_alias_lookup(db: Session) -> dict[str, str]:
    """Load canonical + alias map once from controlled dictionary and DB SkillTaxonomy."""
    lookup: dict[str, str] = {}
    for canonical, (norm, aliases) in CONTROLLED_SKILL_ALIASES.items():
        lookup[canonical.lower()] = norm
        lookup[norm.lower()] = norm
        for a in aliases:
            lookup[a.lower()] = norm

    for row in db.scalars(select(SkillTaxonomy)).all():
        lookup[row.canonical_name.lower()] = row.canonical_name
        for a in row.aliases or []:
            if a and str(a).strip():
                lookup[str(a).strip().lower()] = row.canonical_name
    return lookup


def _parse_list_cell(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        raw_items = [str(x).strip() for x in val if str(x).strip()]
    else:
        s = str(val).strip()
        if not s:
            return []
        if s.startswith("[") and s.endswith("]"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except json.JSONDecodeError:
                pass
        raw_items = [p.strip() for p in re.split(r"[,;|]+", s) if p.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_items:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            out.append(item[:150])
    return out


def normalize_skills_list(
    raw_val: Any,
    alias_lookup: dict[str, str],
) -> tuple[list[str], int, int]:
    """Normalize skills via taxonomy aliases; return (normalized_list, direct_hits, unmapped)."""
    items = _parse_list_cell(raw_val)
    normalized: list[str] = []
    seen: set[str] = set()
    direct_hits = 0
    unmapped = 0
    for item in items:
        canon = alias_lookup.get(item.lower())
        if canon:
            direct_hits += 1
        else:
            canon = item
            unmapped += 1
        k = canon.lower()
        if k not in seen:
            seen.add(k)
            normalized.append(canon)
    return normalized, direct_hits, unmapped


def parse_date_value(val: Any) -> tuple[date | None, str | None]:
    if val is None:
        return None, None
    if isinstance(val, datetime):
        return val.date(), None
    if isinstance(val, date):
        return val, None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        # Excel 1900 date serial fallback
        if 20000 <= float(val) <= 80000:
            base = date(1899, 12, 30)
            return base + timedelta(days=int(val)), None
        return None, "Numeric value outside valid Excel date range."

    s = str(val).strip()
    if not s:
        return None, None
    if s.lower() in {"null", "none", "n/a", "na", "-"}:
        return None, None

    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s[:19], fmt).date(), None
        except ValueError:
            continue
    try:
        return date.fromisoformat(s[:10]), None
    except ValueError:
        return None, f"Invalid date format '{s[:32]}'. Use YYYY-MM-DD."


def parse_years_value(val: Any) -> tuple[float | None, str | None]:
    if val is None:
        return None, None
    if isinstance(val, bool):
        return None, "Experience years must be numeric."
    s = str(val).strip()
    if not s or s.lower() in {"null", "none", "n/a", "na", "-"}:
        return None, None
    cleaned = re.sub(r"\s*(years?|yrs?|\+)\s*$", "", s, flags=re.I).strip()
    try:
        num = float(cleaned)
    except ValueError:
        return None, f"Invalid numeric value '{s[:32]}' for years_experience."
    if not (0.0 <= num <= 70.0) or num != num:
        return None, f"years_experience ({num}) must be between 0 and 70."
    return round(num, 2), None


@dataclass
class EtledRecord:
    payload: dict[str, Any]
    errors: list[dict[str, Any]]
    is_incomplete: bool
    is_contradictory: bool


def normalize_and_validate_record(
    raw_row: dict[str, Any],
    *,
    mapping: dict[str, str],
    alias_lookup: dict[str, str],
    source_type: str,
    actor_id: str | None = None,
    import_id: str | None = None,
    row_number: int | None = None,
) -> EtledRecord:
    """Run Raw -> Validated -> Normalized ETL contract for a single record."""
    mapped: dict[str, Any] = {}
    if mapping:
        for src_col, dest_field in mapping.items():
            if dest_field and src_col in raw_row:
                mapped[dest_field] = raw_row[src_col]
        # Allow canonical fields present directly if not mapped explicitly
        for k, v in raw_row.items():
            if k not in mapping and k not in mapped:
                mapped[k] = v
    else:
        mapped = dict(raw_row)

    errors: list[dict[str, Any]] = []
    flags: list[str] = []

    raw_name = str(mapped.get("full_name") or "").strip()
    if not raw_name:
        errors.append(
            {
                "field": "full_name",
                "code": "REQUIRED_FIELD_MISSING",
                "message": "full_name is required.",
            }
        )
    elif len(raw_name) > 200:
        errors.append(
            {
                "field": "full_name",
                "code": "MAX_LENGTH_EXCEEDED",
                "message": "full_name exceeds 200 characters.",
            }
        )

    raw_email = str(mapped.get("email") or "").strip().lower()
    email_val: str | None = None
    if raw_email and raw_email not in {"null", "none", "n/a", "na"}:
        if not _EMAIL_RE.match(raw_email) or len(raw_email) > 320:
            errors.append(
                {
                    "field": "email",
                    "code": "INVALID_EMAIL_FORMAT",
                    "message": f"Invalid email format: '{raw_email[:60]}'.",
                }
            )
        else:
            email_val = raw_email
    else:
        flags.append("missing_email")

    ext_raw = str(mapped.get("external_key") or "").strip()
    external_key = ext_raw[:128] if ext_raw else None

    title_val = str(mapped.get("current_title") or "").strip()[:200] or None
    employer_val = str(mapped.get("employer") or "").strip()[:200] or None
    location_val = str(mapped.get("location") or "").strip()[:150] or None

    years_val, years_err = parse_years_value(mapped.get("years_experience"))
    if years_err:
        errors.append({"field": "years_experience", "code": "INVALID_NUMBER", "message": years_err})
    elif years_val is None:
        flags.append("missing_experience")

    avail_date, date_err = parse_date_value(mapped.get("availability_date"))
    if date_err:
        errors.append({"field": "availability_date", "code": "INVALID_DATE", "message": date_err})

    skills_norm, direct_skill_hits, unmapped_skills = normalize_skills_list(
        mapped.get("skills"), alias_lookup
    )
    if not skills_norm:
        flags.append("missing_skills")
    elif unmapped_skills > 0:
        flags.append("contains_unmapped_skills")

    quals = _parse_list_cell(mapped.get("qualifications"))
    certs = _parse_list_cell(mapped.get("certifications"))
    projects = _parse_list_cell(mapped.get("projects"))

    raw_status = str(mapped.get("record_status") or "").strip().upper()
    if raw_status and raw_status not in _ALLOWED_STATUSES:
        errors.append(
            {
                "field": "record_status",
                "code": "INVALID_STATUS",
                "message": f"record_status must be one of {sorted(_ALLOWED_STATUSES)}.",
            }
        )
        record_status = "NEEDS_REVIEW"
    else:
        record_status = raw_status or "ACTIVE"

    is_contradictory = False
    if (
        years_val is not None
        and years_val == 0.0
        and title_val
        and _SENIOR_TITLE_RE.search(title_val)
    ):
        is_contradictory = True
        flags.append("contradictory_seniority_experience")
        if record_status == "ACTIVE":
            record_status = "NEEDS_REVIEW"

    populated = sum(
        [
            bool(raw_name),
            bool(email_val),
            bool(title_val),
            bool(employer_val),
            years_val is not None,
            bool(skills_norm),
        ]
    )
    completeness = round(populated / 6.0, 3)
    is_incomplete = populated < 3
    if is_incomplete and record_status == "ACTIVE":
        record_status = "INCOMPLETE"

    total_skills = max(len(skills_norm), 1)
    taxonomy_ratio = direct_skill_hits / total_skills if skills_norm else 0.0
    confidence = round(min(1.0, max(0.2, 0.6 * completeness + 0.4 * taxonomy_ratio)), 3)

    now_iso = datetime.now(UTC).isoformat()
    provenance = {
        "source_type": source_type,
        "import_id": import_id,
        "row_number": row_number,
        "confidence": confidence,
        "updated_at": now_iso,
        "actor_id": actor_id,
    }

    payload = {
        "external_key": external_key,
        "full_name": raw_name[:200],
        "email": email_val,
        "current_title": title_val,
        "employer": employer_val,
        "location": location_val,
        "years_experience": years_val,
        "skills_json": skills_norm,
        "qualifications_json": quals,
        "certifications_json": certs,
        "projects_json": projects,
        "availability_date": avail_date,
        "record_status": record_status,
        "etl_stage": "NORMALIZED",
        "extraction_confidence": confidence,
        "completeness_score": completeness,
        "data_quality_flags_json": flags,
        "raw_data_json": {
            str(k): (v.isoformat() if isinstance(v, (date, datetime)) else v)
            for k, v in raw_row.items()
        },
        "field_provenance_json": provenance,
    }
    return EtledRecord(
        payload=payload,
        errors=errors,
        is_incomplete=is_incomplete,
        is_contradictory=is_contradictory,
    )
