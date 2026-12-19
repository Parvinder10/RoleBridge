import re
from dataclasses import dataclass, field

from app.modules.profiles.extractor import _build_skill_patterns

_PREF_SPLIT_RE = re.compile(
    r"\b(?:preferably|nice to have|bonus|plus|ideally|optional(?:ly)?)\b",
    re.IGNORECASE,
)
_EDU_TERMS_RE = re.compile(
    r"\b(b\.?s\.?|b\.?tech|m\.?s\.?|m\.?tech|ph\.?d\.?|"
    r"bachelor(?:'s)?|master(?:'s)?|computer science|data science)\b",
    re.IGNORECASE,
)
_CERT_TERMS_RE = re.compile(
    r"\b(certified|certification|aws certified|cka|ckad)\b",
    re.IGNORECASE,
)
_STOPWORDS = {
    "find",
    "search",
    "for",
    "with",
    "and",
    "or",
    "the",
    "a",
    "an",
    "in",
    "of",
    "to",
    "who",
    "have",
    "has",
    "experience",
    "experienced",
    "preferably",
    "bonus",
    "plus",
    "ideally",
    "nice",
    "projects",
    "project",
}


@dataclass
class ParsedSearchQuery:
    raw_query: str
    required_skills: list[str] = field(default_factory=list)
    preferred_skills: list[str] = field(default_factory=list)
    education_terms: list[str] = field(default_factory=list)
    certification_terms: list[str] = field(default_factory=list)
    lexical_terms: list[str] = field(default_factory=list)


def parse_search_query(
    query_text: str,
    *,
    explicit_required_skills: list[str] | None = None,
    explicit_preferred_skills: list[str] | None = None,
    taxonomy_names: list[str] | None = None,
    taxonomy_aliases: dict[str, list[str]] | None = None,
) -> ParsedSearchQuery:
    """Deterministically parse natural-language recruiter query into structured concepts."""
    raw = query_text.strip()
    patterns = _build_skill_patterns(taxonomy_names or [], taxonomy_aliases or {})

    parts = _PREF_SPLIT_RE.split(raw, maxsplit=1)
    req_segment = parts[0]
    pref_segment = parts[1] if len(parts) > 1 else ""

    req_skills: list[str] = []
    pref_skills: list[str] = []

    def _match_skills(segment: str, dest: list[str], exclude: set[str]) -> None:
        for canonical, _surface, _is_alias, pat in patterns:
            if canonical in exclude or canonical in dest:
                continue
            if pat.search(segment):
                dest.append(canonical)

    _match_skills(req_segment, req_skills, set())
    _match_skills(pref_segment, pref_skills, set(req_skills))

    # Merge explicit structured skill selections, normalizing aliases if possible
    alias_lookup: dict[str, str] = {}
    for canonical, _surface, _is_alias, _pat in patterns:
        alias_lookup[canonical.lower()] = canonical
        for s in (_surface,):
            alias_lookup[s.lower()] = canonical

    for s in explicit_required_skills or []:
        norm = alias_lookup.get(s.strip().lower(), s.strip())
        if norm and norm not in req_skills:
            req_skills.append(norm)
            if norm in pref_skills:
                pref_skills.remove(norm)

    for s in explicit_preferred_skills or []:
        norm = alias_lookup.get(s.strip().lower(), s.strip())
        if norm and norm not in req_skills and norm not in pref_skills:
            pref_skills.append(norm)

    edu_terms = list(dict.fromkeys(m.group(0) for m in _EDU_TERMS_RE.finditer(raw)))
    cert_terms = list(dict.fromkeys(m.group(0) for m in _CERT_TERMS_RE.finditer(raw)))

    tokens = re.findall(r"[A-Za-z0-9_+#.-]+", raw.lower())
    lex_terms = list(dict.fromkeys(t for t in tokens if len(t) >= 2 and t not in _STOPWORDS))
    for sk in [*req_skills, *pref_skills]:
        for tok in re.findall(r"[A-Za-z0-9_+#.-]+", sk.lower()):
            if tok not in lex_terms:
                lex_terms.append(tok)

    return ParsedSearchQuery(
        raw_query=raw,
        required_skills=req_skills,
        preferred_skills=pref_skills,
        education_terms=edu_terms,
        certification_terms=cert_terms,
        lexical_terms=lex_terms,
    )
