import hashlib
import re
from dataclasses import dataclass, field

EXTRACTOR_NAME = "deterministic_rule_extractor"
EXTRACTOR_VERSION = "1.0.0"
TAXONOMY_ALIAS_VERSION = "2026-v1"

# Controlled, versioned alias dictionary mapping common resume surface forms to canonical names.
CONTROLLED_SKILL_ALIASES: dict[str, tuple[str, list[str]]] = {
    "Python": ("Python", ["python3", "py"]),
    "PostgreSQL": ("PostgreSQL", ["postgres", "psql", "pg"]),
    "TypeScript": ("TypeScript", ["ts"]),
    "JavaScript": ("JavaScript", ["js", "ecmascript"]),
    "Docker": ("Docker", ["docker compose", "docker-compose"]),
    "FastAPI": ("FastAPI", ["fast api"]),
    "React": ("React", ["react.js", "reactjs"]),
    "Next.js": ("Next.js", ["nextjs"]),
    "Kubernetes": ("Kubernetes", ["k8s"]),
    "SQL": ("SQL", []),
    "Git": ("Git", []),
    "Linux": ("Linux", []),
    "Java": ("Java", []),
    "Go": ("Go", ["golang"]),
    "C++": ("C++", []),
    "Amazon Web Services": ("Amazon Web Services", ["aws"]),
}

_SECTION_HEADERS: dict[str, tuple[str, ...]] = {
    "experience": (
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
    ),
    "education": ("education", "academic background", "academics", "qualifications"),
    "projects": ("projects", "key projects", "selected projects"),
    "certifications": ("certifications", "licenses", "licenses & certifications", "certificates"),
    "skills": ("skills", "technical skills", "core competencies", "technologies"),
    "other": ("summary", "objective", "references", "hobbies", "interests"),
}

_DATE_RANGE_RE = re.compile(
    r"(?P<start>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})"
    r"\s*(?:-|–|—|to)\s*"
    r"(?P<end>Present|Current|Now|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})",
    re.IGNORECASE,
)
_SINGLE_YEAR_OR_MONTH_RE = re.compile(
    r"(?P<date>(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\b(?:19|20)\d{2}\b)",
    re.IGNORECASE,
)
_DEGREE_RE = re.compile(
    r"\b(B\.?S\.?|B\.?A\.?|B\.?Tech|B\.?E\.?|M\.?S\.?|M\.?A\.?|M\.?Tech|M\.?B\.?A\.?|Ph\.?D\.?|Bachelor(?:'s)?|Master(?:'s)?|Diploma)\b",
    re.IGNORECASE,
)
_CERT_RE = re.compile(r"\b(Certified|Certification|Certificate)\b", re.IGNORECASE)
_UNRELATED_RE = re.compile(
    r"^(references available|hobbies|interests|marital status|date of birth)\b",
    re.IGNORECASE,
)


@dataclass
class ExtractedSkillItem:
    evidence_block_id: str
    original_text: str
    normalized_name: str
    source_snippet: str
    evidence_type: str  # DIRECT | NORMALIZED
    review_status: str  # EXTRACTED | UNCERTAIN
    dedup_key: str


@dataclass
class ExtractedProfileEntryItem:
    evidence_block_id: str
    entry_type: str  # education | experience | project | certification
    title: str | None
    organization: str | None
    start_date_text: str | None
    end_date_text: str | None
    description: str | None
    source_snippet: str
    evidence_type: str  # DIRECT | NORMALIZED
    review_status: str  # EXTRACTED | UNCERTAIN
    dedup_key: str


@dataclass
class ProfileExtractionResult:
    skills: list[ExtractedSkillItem] = field(default_factory=list)
    entries: list[ExtractedProfileEntryItem] = field(default_factory=list)


def _hash_key(*parts: str) -> str:
    joined = "|".join(p.strip().lower() for p in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _detect_section(line: str) -> str | None:
    cleaned = re.sub(r"[:\-–—]+$", "", line.strip()).strip().lower()
    if len(cleaned) > 40:
        return None
    for section, headers in _SECTION_HEADERS.items():
        if cleaned in headers:
            return section
    return None


def _extract_dates(text: str) -> tuple[str | None, str | None, str]:
    """Extract explicit date range if present; strip date token from text. Never invents dates."""
    m = _DATE_RANGE_RE.search(text)
    if m:
        start = m.group("start").strip()
        end = m.group("end").strip()
        remainder = (text[: m.start()] + " " + text[m.end() :]).strip(" ,()|-–—")
        return start, end, remainder

    m_single = _SINGLE_YEAR_OR_MONTH_RE.search(text)
    if m_single:
        dt = m_single.group("date").strip()
        remainder = (text[: m_single.start()] + " " + text[m_single.end() :]).strip(" ,()|-–—")
        return dt, None, remainder

    return None, None, text.strip()


def _split_title_org(text: str) -> tuple[str | None, str | None]:
    for sep in (" | ", " at ", " — ", " - ", ", "):
        if sep in text:
            left, right = text.split(sep, 1)
            t = left.strip(" -|•") or None
            o = right.strip(" -|•") or None
            return t, o
    cleaned = text.strip(" -|•")
    return (cleaned or None), None


def _build_skill_patterns(
    taxonomy_names: list[str], taxonomy_aliases: dict[str, list[str]]
) -> list[tuple[str, str, bool, re.Pattern[str]]]:
    patterns: list[tuple[str, str, bool, re.Pattern[str]]] = []
    seen_surface: set[str] = set()

    merged: dict[str, list[str]] = {
        canonical: list(aliases) for canonical, (_, aliases) in CONTROLLED_SKILL_ALIASES.items()
    }
    for name in taxonomy_names:
        merged.setdefault(name, [])
        for alias in taxonomy_aliases.get(name, []):
            if alias not in merged[name]:
                merged[name].append(alias)

    for canonical, aliases in merged.items():
        for surface, is_alias in [(canonical, False), *[(a, True) for a in aliases]]:
            key = surface.lower().strip()
            if not key or key in seen_surface:
                continue
            seen_surface.add(key)
            escaped = re.escape(surface)
            pat = re.compile(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_+])", re.IGNORECASE)
            patterns.append((canonical, surface, is_alias, pat))

    return patterns


def extract_structured_profile(
    blocks: list[tuple[str, str]],
    *,
    taxonomy_names: list[str],
    taxonomy_aliases: dict[str, list[str]],
) -> ProfileExtractionResult:
    """Deterministically extract evidence-linked skills and profile entries from text blocks.

    `blocks` is a list of `(evidence_block_id, effective_text)` pairs.
    """
    result = ProfileExtractionResult()
    skill_patterns = _build_skill_patterns(taxonomy_names, taxonomy_aliases)
    seen_skill_keys: set[str] = set()
    seen_entry_keys: set[str] = set()

    current_section = "header"

    for block_id, text in blocks:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for line in lines:
            if _UNRELATED_RE.match(line):
                continue

            detected = _detect_section(line)
            if detected is not None:
                current_section = detected
                continue

            # 1. Skill extraction across relevant sections (skip 'other' like hobbies/references)
            if current_section != "other":
                for canonical, _surface, is_alias, pat in skill_patterns:
                    m = pat.search(line)
                    if m:
                        original_wording = m.group(0)
                        dkey = _hash_key(block_id, canonical)
                        if dkey in seen_skill_keys:
                            continue
                        seen_skill_keys.add(dkey)
                        ev_type = (
                            "NORMALIZED"
                            if (is_alias or original_wording.lower() != canonical.lower())
                            else "DIRECT"
                        )
                        rev_status = (
                            "UNCERTAIN"
                            if (
                                is_alias
                                and len(original_wording) <= 3
                                and current_section != "skills"
                            )
                            else "EXTRACTED"
                        )
                        result.skills.append(
                            ExtractedSkillItem(
                                evidence_block_id=block_id,
                                original_text=original_wording,
                                normalized_name=canonical,
                                source_snippet=line[:500],
                                evidence_type=ev_type,
                                review_status=rev_status,
                                dedup_key=dkey,
                            )
                        )

            # 2. Structured section entry extraction
            if current_section == "experience":
                start_dt, end_dt, remainder = _extract_dates(line)
                title, org = _split_title_org(remainder)
                if title:
                    rev_status = "EXTRACTED" if (org and start_dt) else "UNCERTAIN"
                    dkey = _hash_key(block_id, "experience", line)
                    if dkey not in seen_entry_keys:
                        seen_entry_keys.add(dkey)
                        result.entries.append(
                            ExtractedProfileEntryItem(
                                evidence_block_id=block_id,
                                entry_type="experience",
                                title=title[:255],
                                organization=org[:255] if org else None,
                                start_date_text=start_dt,
                                end_date_text=end_dt,
                                description=None,
                                source_snippet=line[:500],
                                evidence_type="DIRECT",
                                review_status=rev_status,
                                dedup_key=dkey,
                            )
                        )

            elif current_section == "education" or (
                current_section == "header" and _DEGREE_RE.search(line)
            ):
                start_dt, end_dt, remainder = _extract_dates(line)
                title, org = _split_title_org(remainder)
                if title:
                    rev_status = "EXTRACTED" if org else "UNCERTAIN"
                    dkey = _hash_key(block_id, "education", line)
                    if dkey not in seen_entry_keys:
                        seen_entry_keys.add(dkey)
                        result.entries.append(
                            ExtractedProfileEntryItem(
                                evidence_block_id=block_id,
                                entry_type="education",
                                title=title[:255],
                                organization=org[:255] if org else None,
                                start_date_text=start_dt,
                                end_date_text=end_dt,
                                description=None,
                                source_snippet=line[:500],
                                evidence_type="DIRECT",
                                review_status=rev_status,
                                dedup_key=dkey,
                            )
                        )

            elif current_section == "projects":
                start_dt, end_dt, remainder = _extract_dates(line)
                title, desc = _split_title_org(remainder)
                if title:
                    dkey = _hash_key(block_id, "project", line)
                    if dkey not in seen_entry_keys:
                        seen_entry_keys.add(dkey)
                        result.entries.append(
                            ExtractedProfileEntryItem(
                                evidence_block_id=block_id,
                                entry_type="project",
                                title=title[:255],
                                organization=None,
                                start_date_text=start_dt,
                                end_date_text=end_dt,
                                description=desc,
                                source_snippet=line[:500],
                                evidence_type="DIRECT",
                                review_status="EXTRACTED" if desc else "UNCERTAIN",
                                dedup_key=dkey,
                            )
                        )

            elif current_section == "certifications" or (
                current_section not in ("experience", "education", "projects", "other")
                and _CERT_RE.search(line)
            ):
                start_dt, end_dt, remainder = _extract_dates(line)
                title, org = _split_title_org(remainder)
                if title:
                    dkey = _hash_key(block_id, "certification", line)
                    if dkey not in seen_entry_keys:
                        seen_entry_keys.add(dkey)
                        result.entries.append(
                            ExtractedProfileEntryItem(
                                evidence_block_id=block_id,
                                entry_type="certification",
                                title=title[:255],
                                organization=org[:255] if org else None,
                                start_date_text=start_dt,
                                end_date_text=end_dt,
                                description=None,
                                source_snippet=line[:500],
                                evidence_type="DIRECT",
                                review_status="EXTRACTED",
                                dedup_key=dkey,
                            )
                        )

    return result
