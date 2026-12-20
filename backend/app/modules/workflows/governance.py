import re
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions?", re.IGNORECASE),
    re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior)\s+rules?", re.IGNORECASE),
    re.compile(r"(?:^|\n)\s*(?:system|assistant|developer)\s*:", re.IGNORECASE),
    re.compile(r"override\s+(?:eligibility|approval|assessment|ranking)", re.IGNORECASE),
    re.compile(r"mark\s+(?:this\s+candidate|me)\s+(?:as\s+)?(?:eligible|verified)", re.IGNORECASE),
)

_PROTECTED_TERMS_RE = re.compile(
    r"\b(?:gender|race|ethnicity|religion|nationality|age|marital status|disability|pregnant)\b",
    re.IGNORECASE,
)


def detect_prompt_injection(text: str | None) -> list[str]:
    if not text:
        return []
    hits: list[str] = []
    for pat in _INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(m.group(0)[:80])
    return hits


def sanitize_untrusted_text(text: str | None, *, max_len: int = 400) -> tuple[str, list[str]]:
    """Strip control/injection directives from untrusted document or tool text."""
    if not text:
        return "", []
    flags = detect_prompt_injection(text)
    cleaned = text
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub("[FILTERED_UNTRUSTED_DIRECTIVE]", cleaned)
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_len], flags


def map_skill_or_entry_provenance(*, review_status: str, evidence_type: str) -> str:
    """Map internal profile statuses to canonical governance provenance labels."""
    if review_status in {"CONFIRMED", "CORRECTED"}:
        return "VERIFIED"
    if evidence_type == "INFERRED":
        return "INFERRED"
    if review_status == "UNCERTAIN":
        return "UNABLE_TO_VERIFY"
    return "SELF_REPORTED"


def map_credential_provenance(status_val: str) -> str:
    if status_val == "verified":
        return "VERIFIED"
    if status_val in {"rejected", "expired", "unable_to_verify"}:
        return "UNABLE_TO_VERIFY"
    return "SELF_REPORTED"


class ReasonerCandidateNote(BaseModel):
    candidate_id: str
    summary: str = Field(min_length=5, max_length=600)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    missing_items: list[str] = Field(default_factory=list)


class StructuredReasonerOutput(BaseModel):
    model_name: str
    model_version: str
    candidate_notes: list[ReasonerCandidateNote] = Field(default_factory=list)
    uncertainty_notes: list[str] = Field(default_factory=list)


class StructuredReasoner(Protocol):
    model_name: str
    model_version: str

    def summarize_comparison(
        self,
        *,
        job_title: str,
        candidates_payload: list[dict[str, Any]],
    ) -> StructuredReasonerOutput: ...


class DeterministicWorkflowReasoner:
    """Deterministic, reproducible fallback reasoner requiring no external LLM API."""

    model_name = "deterministic_evidence_synthesizer"
    model_version = "1.0.0"

    def summarize_comparison(
        self,
        *,
        job_title: str,
        candidates_payload: list[dict[str, Any]],
    ) -> StructuredReasonerOutput:
        notes: list[ReasonerCandidateNote] = []
        uncertainties: list[str] = []
        for c in candidates_payload:
            ev_ids = [str(eid) for eid in c.get("evidence_ids", []) if eid]
            missing = [str(m) for m in c.get("missing_requirements", [])]
            elig = c.get("eligibility_status", "INSUFFICIENT_EVIDENCE")
            verified_cnt = int(c.get("verified_count", 0))
            inferred_cnt = int(c.get("inferred_count", 0))
            summary = (
                f"For '{job_title}', deterministic eligibility={elig}, "
                f"verified_evidence={verified_cnt}, inferred_evidence={inferred_cnt}."
            )
            if missing:
                summary += f" Missing/unverified requirements: {', '.join(missing[:5])}."
            notes.append(
                ReasonerCandidateNote(
                    candidate_id=str(c["candidate_id"]),
                    summary=summary,
                    cited_evidence_ids=ev_ids[:10],
                    missing_items=missing,
                )
            )
            if elig != "ELIGIBLE" or not ev_ids:
                uncertainties.append(
                    f"Candidate {c['candidate_id']} requires evidence review ({elig})."
                )
        return StructuredReasonerOutput(
            model_name=self.model_name,
            model_version=self.model_version,
            candidate_notes=notes,
            uncertainty_notes=uncertainties,
        )


def validate_reasoner_output(
    raw_output: StructuredReasonerOutput | dict[str, Any],
    *,
    allowed_evidence_ids_by_candidate: dict[str, set[str]],
) -> tuple[StructuredReasonerOutput, list[str]]:
    """Validate schema, strip protected attributes, and drop ungrounded evidence."""
    warnings: list[str] = []
    try:
        parsed = (
            raw_output
            if isinstance(raw_output, StructuredReasonerOutput)
            else StructuredReasonerOutput.model_validate(raw_output)
        )
    except ValidationError as exc:
        raise ValueError(f"Invalid structured reasoner output: {exc}") from exc

    cleaned_notes: list[ReasonerCandidateNote] = []
    for note in parsed.candidate_notes:
        allowed_ids = allowed_evidence_ids_by_candidate.get(note.candidate_id, set())
        valid_ids = [eid for eid in note.cited_evidence_ids if eid in allowed_ids]
        dropped = len(note.cited_evidence_ids) - len(valid_ids)
        if dropped > 0:
            warnings.append(
                f"Dropped {dropped} ungrounded evidence reference(s) for {note.candidate_id}."
            )
        safe_summary, inj_flags = sanitize_untrusted_text(note.summary, max_len=600)
        if inj_flags:
            warnings.append(
                f"Filtered prompt-injection pattern in summary for {note.candidate_id}."
            )
        if _PROTECTED_TERMS_RE.search(safe_summary):
            safe_summary = _PROTECTED_TERMS_RE.sub("[REDACTED_ATTR]", safe_summary)
            warnings.append("Redacted protected-attribute term from reasoner summary.")
        cleaned_notes.append(
            ReasonerCandidateNote(
                candidate_id=note.candidate_id,
                summary=safe_summary,
                cited_evidence_ids=valid_ids,
                missing_items=note.missing_items,
            )
        )

    return (
        StructuredReasonerOutput(
            model_name=parsed.model_name,
            model_version=parsed.model_version,
            candidate_notes=cleaned_notes,
            uncertainty_notes=parsed.uncertainty_notes,
        ),
        warnings,
    )


def redact_sensitive_args(args: dict[str, Any]) -> dict[str, Any]:
    """Redact credentials, tokens, or raw document blobs before audit persistence."""
    redacted: dict[str, Any] = {}
    sensitive_keys = {"password", "token", "secret", "csrf", "cookie", "raw_text", "email"}
    for k, v in args.items():
        if any(sk in k.lower() for sk in sensitive_keys):
            redacted[k] = "[REDACTED]"
        elif isinstance(v, str) and len(v) > 200:
            redacted[k] = v[:200] + "..."
        else:
            redacted[k] = v
    return redacted


ToolPermissionMode = Literal["READ_ONLY", "STATE_CHANGING"]
