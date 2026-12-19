import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

RULE_ENGINE_VERSION = "1.0.0"

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_MON_YYYY_RE = re.compile(r"^([A-Za-z]{3,9})\s+(\d{4})$")
_MM_YYYY_RE = re.compile(r"^(\d{1,2})/(\d{4})$")
_YYYY_MM_RE = re.compile(r"^(\d{4})-(\d{1,2})$")
_YYYY_RE = re.compile(r"^(\d{4})$")
_CURRENT_WORDS = {"present", "current", "now", "ongoing"}


def parse_year_month(raw: str | None, *, eval_now: datetime) -> int | None:
    """Parse explicit YYYY, MM/YYYY, YYYY-MM, Mon YYYY, or Present into month index."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    low = text.lower()
    if low in _CURRENT_WORDS:
        return eval_now.year * 12 + (eval_now.month - 1)

    m = _MON_YYYY_RE.match(text)
    if m:
        mon = _MONTHS.get(m.group(1).lower())
        yr = int(m.group(2))
        if mon and 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1)
        return None

    m = _MM_YYYY_RE.match(text)
    if m:
        mon, yr = int(m.group(1)), int(m.group(2))
        if 1 <= mon <= 12 and 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1)
        return None

    m = _YYYY_MM_RE.match(text)
    if m:
        yr, mon = int(m.group(1)), int(m.group(2))
        if 1 <= mon <= 12 and 1950 <= yr <= 2100:
            return yr * 12 + (mon - 1)
        return None

    m = _YYYY_RE.match(text)
    if m:
        yr = int(m.group(1))
        if 1950 <= yr <= 2100:
            return yr * 12
        return None

    return None


def merge_month_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping [start_ym, end_ym] intervals so concurrent roles are not double-counted."""
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[int, int]] = [ordered[0]]
    for s, e in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _keywords_for_requirement(label: str, specification: dict) -> list[str]:
    explicit = specification.get("keywords")
    if isinstance(explicit, list) and explicit:
        return [str(k).strip().lower() for k in explicit if str(k).strip()]
    stop = {"with", "and", "or", "in", "of", "the", "a", "an", "for", "years", "year", "experience"}
    tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9_+#.-]+", label)
        if len(t) >= 2 and t.lower() not in stop
    ]
    return tokens or [label.strip().lower()]


@dataclass
class CriterionEvalOutput:
    job_requirement_id: str
    requirement_snapshot: dict
    status: str
    evidence_refs: list[dict] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    candidate_explanation: str = ""
    internal_explanation: str = ""


@dataclass
class AssessmentEvalOutput:
    overall_status: str
    required_met_count: int
    required_missing_count: int
    required_unmet_count: int
    preferred_met_count: int
    criteria: list[CriterionEvalOutput]


def _make_skill_ref(sk, block_pages: dict[str, int | None]) -> dict:
    return {
        "target_type": "skill",
        "target_id": str(sk.id),
        "evidence_block_id": str(sk.evidence_block_id),
        "resume_id": str(sk.resume_id),
        "page_number": block_pages.get(str(sk.evidence_block_id)),
        "source_snippet": sk.source_snippet,
        "review_status": sk.review_status,
        "evidence_type": sk.evidence_type,
        "evidence_purged": False,
    }


def _make_entry_ref(ent, block_pages: dict[str, int | None]) -> dict:
    return {
        "target_type": "entry",
        "target_id": str(ent.id),
        "evidence_block_id": str(ent.evidence_block_id),
        "resume_id": str(ent.resume_id),
        "page_number": block_pages.get(str(ent.evidence_block_id)),
        "source_snippet": ent.source_snippet,
        "review_status": ent.review_status,
        "evidence_type": "DIRECT",
        "evidence_purged": False,
    }


def evaluate_requirements(
    *,
    requirements: list,
    skills: list,
    entries: list,
    taxonomy_by_id: dict,
    block_pages: dict[str, int | None],
    eval_now: datetime | None = None,
) -> AssessmentEvalOutput:
    """Deterministically evaluate published job requirements against structured profile data."""
    now = eval_now or datetime.now(UTC)
    criteria_out: list[CriterionEvalOutput] = []

    req_met = 0
    req_missing = 0
    req_unmet = 0
    pref_met = 0

    for req in requirements:
        req_skill = taxonomy_by_id.get(str(req.skill_id)) if req.skill_id else None
        canonical_skill = req_skill.canonical_name if req_skill else req.label.strip()
        snap = {
            "requirement_type": req.requirement_type,
            "priority": req.priority,
            "label": req.label,
            "skill_id": str(req.skill_id) if req.skill_id else None,
            "canonical_skill_name": canonical_skill if req.requirement_type == "skill" else None,
            "min_years": float(req.min_years) if req.min_years is not None else None,
            "specification": dict(req.specification or {}),
        }

        if req.requirement_type == "skill":
            res = _eval_skill(
                req=req,
                req_skill=req_skill,
                canonical_skill=canonical_skill,
                skills=skills,
                block_pages=block_pages,
                snap=snap,
            )
        elif req.requirement_type == "experience":
            res = _eval_experience(
                req=req,
                entries=entries,
                block_pages=block_pages,
                snap=snap,
                eval_now=now,
            )
        elif req.requirement_type in ("education", "certification"):
            res = _eval_credential(
                req=req,
                entries=entries,
                block_pages=block_pages,
                snap=snap,
            )
        else:
            # work_auth: never fabricated from resume text
            res = CriterionEvalOutput(
                job_requirement_id=str(req.id),
                requirement_snapshot=snap,
                status="INSUFFICIENT_EVIDENCE",
                evidence_refs=[],
                missing_information=["work_authorization_not_collected"],
                candidate_explanation=(
                    f"Work authorization for '{req.label}' was not collected from your resume."
                ),
                internal_explanation=(
                    f"Requirement '{req.label}' (work_auth): explicit work authorization "
                    "attestation is not collected in resume profiles; marked INSUFFICIENT_EVIDENCE."
                ),
            )

        criteria_out.append(res)
        if req.priority == "required":
            if res.status == "ELIGIBLE":
                req_met += 1
            elif res.status == "NOT_ELIGIBLE":
                req_unmet += 1
            else:
                req_missing += 1
        elif res.status == "ELIGIBLE":
            pref_met += 1

    has_required = any(r.priority == "required" for r in requirements)
    if not has_required:
        overall = "INSUFFICIENT_EVIDENCE"
    elif req_unmet > 0:
        overall = "NOT_ELIGIBLE"
    elif req_missing > 0:
        overall = "INSUFFICIENT_EVIDENCE"
    else:
        overall = "ELIGIBLE"

    return AssessmentEvalOutput(
        overall_status=overall,
        required_met_count=req_met,
        required_missing_count=req_missing,
        required_unmet_count=req_unmet,
        preferred_met_count=pref_met,
        criteria=criteria_out,
    )


def _eval_skill(
    *,
    req,
    req_skill,
    canonical_skill: str,
    skills: list,
    block_pages: dict[str, int | None],
    snap: dict,
) -> CriterionEvalOutput:
    exact = [
        sk
        for sk in skills
        if (req.skill_id and sk.skill_taxonomy_id == req.skill_id)
        or sk.normalized_name.strip().lower() == canonical_skill.lower()
    ]
    if exact:
        confirmed_or_extracted = [sk for sk in exact if sk.review_status != "UNCERTAIN"]
        chosen = confirmed_or_extracted or exact
        refs = [_make_skill_ref(sk, block_pages) for sk in chosen]
        if not confirmed_or_extracted:
            return CriterionEvalOutput(
                job_requirement_id=str(req.id),
                requirement_snapshot=snap,
                status="INSUFFICIENT_EVIDENCE",
                evidence_refs=refs,
                missing_information=[f"skill_confirmation:{canonical_skill}"],
                candidate_explanation=(
                    f"'{canonical_skill}' was found with uncertain extraction status; "
                    "please review or confirm this skill in your profile."
                ),
                internal_explanation=(
                    f"Matched '{canonical_skill}' only as UNCERTAIN; requires human/candidate "
                    "verification before treating as ELIGIBLE."
                ),
            )
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="ELIGIBLE",
            evidence_refs=refs,
            missing_information=[],
            candidate_explanation=f"Verified evidence found for skill '{canonical_skill}'.",
            internal_explanation=(
                f"Matched exact skill '{canonical_skill}' via {len(refs)} profile skill "
                f"evidence record(s)."
            ),
        )

    # Check related skills without ever promoting them to ELIGIBLE
    related_ids = set(str(x) for x in (req_skill.related_skill_ids or [])) if req_skill else set()
    related_matches = [
        sk for sk in skills if sk.skill_taxonomy_id and str(sk.skill_taxonomy_id) in related_ids
    ]
    if related_matches:
        refs = [_make_skill_ref(sk, block_pages) for sk in related_matches]
        rel_names = ", ".join(sorted({sk.normalized_name for sk in related_matches}))
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=refs,
            missing_information=[
                "direct_skill_evidence_missing",
                f"related_skill_only:{rel_names}",
            ],
            candidate_explanation=(
                f"Direct evidence for '{canonical_skill}' was not found. Related skill(s) "
                f"({rel_names}) were found, which are not treated as equivalent."
            ),
            internal_explanation=(
                f"Direct skill '{canonical_skill}' absent; related skill(s) [{rel_names}] found "
                "but never promoted to equivalent match. Marked INSUFFICIENT_EVIDENCE."
            ),
        )

    return CriterionEvalOutput(
        job_requirement_id=str(req.id),
        requirement_snapshot=snap,
        status="INSUFFICIENT_EVIDENCE",
        evidence_refs=[],
        missing_information=[f"skill:{canonical_skill}"],
        candidate_explanation=f"No resume evidence found yet for skill '{canonical_skill}'.",
        internal_explanation=(
            f"No skill evidence for '{canonical_skill}' in structured profile; "
            "missing evidence does not prove ineligibility."
        ),
    )


def _eval_experience(
    *,
    req,
    entries: list,
    block_pages: dict[str, int | None],
    snap: dict,
    eval_now: datetime,
) -> CriterionEvalOutput:
    exp_entries = [e for e in entries if e.entry_type == "experience"]
    keywords = _keywords_for_requirement(req.label, req.specification or {})
    matched = [
        e
        for e in exp_entries
        if any(
            kw in f"{e.title or ''} {e.organization or ''} {e.description or ''}".lower()
            for kw in keywords
        )
    ]

    if not matched:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=[],
            missing_information=["matching_experience_evidence_missing"],
            candidate_explanation=f"No matching work experience evidence found for '{req.label}'.",
            internal_explanation=(
                f"No experience entries matched keywords {keywords}; marked INSUFFICIENT_EVIDENCE."
            ),
        )

    refs = [_make_entry_ref(e, block_pages) for e in matched]

    # Detect contradictory dates on same organization+title or inverted start/end dates
    seen_role_dates: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    contradictions: list[str] = []
    intervals: list[tuple[int, int]] = []
    has_incomplete = False

    for e in matched:
        if e.review_status == "UNCERTAIN":
            has_incomplete = True
        s_ym = parse_year_month(e.start_date_text, eval_now=eval_now)
        e_ym = parse_year_month(e.end_date_text, eval_now=eval_now)

        role_key = ((e.organization or "").strip().lower(), (e.title or "").strip().lower())
        if role_key != ("", ""):
            prev = seen_role_dates.get(role_key)
            cur = (e.start_date_text, e.end_date_text)
            if prev is not None and prev != cur:
                contradictions.append(
                    f"conflicting_dates_for_{e.title or 'role'}_{e.organization or 'org'}"
                )
            seen_role_dates[role_key] = cur

        if s_ym is not None and e_ym is not None:
            if s_ym > e_ym:
                contradictions.append(f"start_after_end:{e.start_date_text}>{e.end_date_text}")
            else:
                intervals.append((s_ym, e_ym))
        else:
            has_incomplete = True

    if contradictions:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=refs,
            missing_information=contradictions,
            candidate_explanation=(
                f"Conflicting employment dates were found for '{req.label}' "
                "and require clarification."
            ),
            internal_explanation=(
                f"Contradictory employment date evidence detected ({', '.join(contradictions)}); "
                "marked INSUFFICIENT_EVIDENCE for human verification."
            ),
        )

    if req.min_years is None:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="ELIGIBLE",
            evidence_refs=refs,
            missing_information=[],
            candidate_explanation=f"Relevant work experience found for '{req.label}'.",
            internal_explanation=(
                f"Matched {len(matched)} experience entry(ies) for '{req.label}' "
                "(no minimum duration specified)."
            ),
        )

    merged = merge_month_intervals(intervals)
    total_months = sum(max(1, e - s) for s, e in merged)
    total_years = round(total_months / 12.0, 2)
    min_years = float(req.min_years)

    if total_years >= min_years:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="ELIGIBLE",
            evidence_refs=refs,
            missing_information=[],
            candidate_explanation=(
                f"Verified {total_years} year(s) of relevant experience for '{req.label}'."
            ),
            internal_explanation=(
                f"Merged {len(merged)} non-overlapping interval(s) = {total_months} months "
                f"({total_years} years) >= {min_years} required years."
            ),
        )

    if has_incomplete:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=refs,
            missing_information=["experience_dates_incomplete"],
            candidate_explanation=(
                f"Experience entries for '{req.label}' have incomplete or ambiguous dates, "
                f"so {min_years} year(s) could not be confirmed."
            ),
            internal_explanation=(
                f"Confirmed {total_years} years from complete intervals (< {min_years}), "
                "but incomplete/uncertain dates exist; marked INSUFFICIENT_EVIDENCE."
            ),
        )

    return CriterionEvalOutput(
        job_requirement_id=str(req.id),
        requirement_snapshot=snap,
        status="NOT_ELIGIBLE",
        evidence_refs=refs,
        missing_information=[],
        candidate_explanation=(
            f"Complete resume dates show {total_years} year(s) of experience for '{req.label}', "
            f"below the {min_years} year requirement."
        ),
        internal_explanation=(
            f"All matching experience intervals are complete and unambiguous: "
            f"{total_years} years < {min_years} required years -> NOT_ELIGIBLE."
        ),
    )


def _eval_credential(
    *,
    req,
    entries: list,
    block_pages: dict[str, int | None],
    snap: dict,
) -> CriterionEvalOutput:
    target_type = req.requirement_type
    cred_entries = [e for e in entries if e.entry_type == target_type]
    keywords = _keywords_for_requirement(req.label, req.specification or {})
    matched = [
        e
        for e in cred_entries
        if any(
            kw in f"{e.title or ''} {e.organization or ''} {e.description or ''}".lower()
            for kw in keywords
        )
    ]
    if not matched:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=[],
            missing_information=[f"{target_type}:{req.label}"],
            candidate_explanation=f"No {target_type} evidence found yet for '{req.label}'.",
            internal_explanation=(
                f"No {target_type} entries matched '{req.label}'; marked INSUFFICIENT_EVIDENCE."
            ),
        )

    confirmed = [e for e in matched if e.review_status != "UNCERTAIN"]
    refs = [_make_entry_ref(e, block_pages) for e in (confirmed or matched)]
    if not confirmed:
        return CriterionEvalOutput(
            job_requirement_id=str(req.id),
            requirement_snapshot=snap,
            status="INSUFFICIENT_EVIDENCE",
            evidence_refs=refs,
            missing_information=[f"{target_type}_confirmation:{req.label}"],
            candidate_explanation=(
                f"{target_type.capitalize()} entry for '{req.label}' requires confirmation."
            ),
            internal_explanation=(
                f"Matched {target_type} entry for '{req.label}' has UNCERTAIN status."
            ),
        )

    return CriterionEvalOutput(
        job_requirement_id=str(req.id),
        requirement_snapshot=snap,
        status="ELIGIBLE",
        evidence_refs=refs,
        missing_information=[],
        candidate_explanation=f"Verified {target_type} evidence for '{req.label}'.",
        internal_explanation=f"Matched {len(refs)} {target_type} entry(ies) for '{req.label}'.",
    )
