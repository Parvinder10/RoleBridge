import io
import uuid
from pathlib import Path

import docx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.embeddings import EmbeddingError
from app.models.identity import RoleName
from app.models.search import CandidateSearchDocument, SearchRun
from app.modules.search.indexer import sync_candidate_search_document
from app.modules.search.query_parser import parse_search_query
from scripts.import_onet import import_onet_tsv
from tests.conftest import create_user_with_role

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _make_docx(lines: list[str]) -> bytes:
    doc = docx.Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _login_user(client: TestClient, db_session: Session, email: str, role: RoleName) -> str:
    password = "StrongPassword123!"
    create_user_with_role(db_session, email=email, password=password, role_name=role)
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return resp.json()["csrf_token"]


def _register_and_build_profile(
    client: TestClient,
    email: str,
    full_name: str,
    lines: list[str],
) -> tuple[str, str, str]:
    reg = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "StrongPassword123!", "full_name": full_name},
    )
    assert reg.status_code == 201
    data = reg.json()
    csrf = data["csrf_token"]
    candidate_id = data["user"]["candidate_id"]

    up = client.post(
        "/api/v1/resumes",
        files={
            "file": (f"{full_name.lower().replace(' ', '_')}.docx", _make_docx(lines), DOCX_MIME)
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert up.status_code == 201
    resume_id = up.json()["id"]

    ext = client.post(f"/api/v1/resumes/{resume_id}/extract", headers={"X-CSRF-Token": csrf})
    assert ext.status_code == 200

    pext = client.post(
        f"/api/v1/resumes/{resume_id}/profile/extract", headers={"X-CSRF-Token": csrf}
    )
    assert pext.status_code == 200
    return csrf, candidate_id, resume_id


def test_query_parser_separates_required_preferred_aliases_and_credentials() -> None:
    parsed = parse_search_query(
        "Find Python backend developers with postgres and FastAPI experience, "
        "preferably with k8s and AWS Certified Developer plus B.S. Computer Science"
    )
    assert "Python" in parsed.required_skills
    assert "PostgreSQL" in parsed.required_skills
    assert "FastAPI" in parsed.required_skills
    assert "Kubernetes" in parsed.preferred_skills
    assert "Python" not in parsed.preferred_skills
    assert any("aws" in c.lower() or "certified" in c.lower() for c in parsed.certification_terms)
    assert any(
        "computer science" in e.lower() or "b.s" in e.lower() for e in parsed.education_terms
    )


def test_search_rbac_boundaries(
    client: TestClient,
    db_session: Session,
) -> None:
    # Candidate cannot call search or search health
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"cand.search.{uuid.uuid4().hex[:6]}@example.com",
            "password": "StrongPassword123!",
            "full_name": "Candidate Denied",
        },
    )
    assert reg.status_code == 201
    cand_csrf = reg.json()["csrf_token"]

    denied_search = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python"},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert denied_search.status_code == 403

    denied_health = client.get("/api/v1/search/health")
    assert denied_health.status_code == 403

    # Recruiter, Reviewer, and Admin are all authorized
    for role in (RoleName.RECRUITER, RoleName.REVIEWER, RoleName.ADMIN):
        csrf = _login_user(
            client, db_session, f"{role.value.lower()}.{uuid.uuid4().hex[:6]}@example.com", role
        )
        ok_health = client.get("/api/v1/search/health")
        assert ok_health.status_code == 200
        ok_search = client.post(
            "/api/v1/search/candidates",
            json={"query_text": "Python"},
            headers={"X-CSRF-Token": csrf},
        )
        assert ok_search.status_code == 200


def test_hybrid_search_ranking_evidence_filters_and_determinism(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "search_store"))
    get_settings.cache_clear()

    sample_tsv = Path(__file__).resolve().parent.parent / "data" / "onet_v29_sample.tsv"
    import_onet_tsv(db_session, sample_tsv)

    tag = uuid.uuid4().hex[:6]
    # Candidate A: exact required + preferred skills + certification + education
    _, cid_a, rid_a = _register_and_build_profile(
        client,
        f"alice.{tag}@example.com",
        "Alice Backend",
        [
            "Skills",
            "Python, postgres, FastAPI, k8s, Docker",
            "Work Experience",
            "Senior Backend Engineer | CloudScale Inc | 2021 - Present",
            "Education",
            "B.S. Computer Science | Metro University | 2016 - 2020",
            "Projects",
            "Distributed Task Queue | Built async PostgreSQL worker in Python",
            "Certifications",
            "AWS Certified Developer | Amazon Web Services | 2023",
        ],
    )

    # Candidate B: partial skills (only Python), incomplete profile (no edu/certs)
    _, cid_b, _ = _register_and_build_profile(
        client,
        f"bob.{tag}@example.com",
        "Bob Partial",
        [
            "Skills",
            "Python, SQL",
            "Work Experience",
            "Software Developer | Local Works | 2022 - 2024",
        ],
    )

    # Candidate C: unrelated skills
    _, cid_c, _ = _register_and_build_profile(
        client,
        f"carol.{tag}@example.com",
        "Carol Frontend",
        [
            "Skills",
            "React, CSS, Figma",
            "Work Experience",
            "UI Designer | Creative Studio | 2020 - 2024",
        ],
    )

    rec_csrf = _login_user(client, db_session, f"rec.{tag}@example.com", RoleName.RECRUITER)

    # 1. Hybrid search: Alice ranks #1, Bob is not excluded without strict required filter
    payload = {
        "query_text": "Python backend developer with PostgreSQL and FastAPI, preferably k8s",
        "mode": "hybrid",
        "limit": 10,
        "offset": 0,
    }
    res1 = client.post(
        "/api/v1/search/candidates",
        json=payload,
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["semantic_available"] is True
    assert body1["mode"] == "hybrid"
    assert body1["total_count"] >= 2

    ids1 = [r["candidate_id"] for r in body1["results"]]
    assert cid_a in ids1
    assert cid_b in ids1
    assert ids1.index(cid_a) < ids1.index(cid_b)
    assert cid_c not in ids1 or ids1.index(cid_b) < ids1.index(cid_c)

    top = next(r for r in body1["results"] if r["candidate_id"] == cid_a)
    assert top["rank"] >= 1
    assert top["rrf_score"] > 0
    assert top["lexical_score"] is not None
    assert top["semantic_score"] is not None
    assert top["resume_id"] == rid_a
    assert any(s["normalized_name"] == "Python" for s in top["matched_required_skills"])
    assert any(s["normalized_name"] == "PostgreSQL" for s in top["matched_required_skills"])
    assert any(s["normalized_name"] == "Kubernetes" for s in top["matched_preferred_skills"])
    assert len(top["evidence_references"]) > 0
    assert "Matched" in top["explanation_text"]

    # 2. Determinism: identical query returns identical order & scores
    res2 = client.post(
        "/api/v1/search/candidates",
        json=payload,
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res2.status_code == 200
    body2 = res2.json()
    assert [r["candidate_id"] for r in body2["results"]] == ids1
    assert [r["rrf_score"] for r in body2["results"]] == [r["rrf_score"] for r in body1["results"]]

    # 3. Lexical-only and Semantic-only modes work cleanly
    lex_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "PostgreSQL FastAPI", "mode": "lexical"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert lex_res.status_code == 200
    lex_ids = [r["candidate_id"] for r in lex_res.json()["results"]]
    assert cid_a in lex_ids
    assert lex_res.json()["results"][0]["semantic_score"] is None

    sem_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Distributed Task Queue async PostgreSQL worker", "mode": "semantic"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert sem_res.status_code == 200
    sem_ids = [r["candidate_id"] for r in sem_res.json()["results"]]
    assert cid_a in sem_ids
    assert cid_c not in sem_ids or sem_ids.index(cid_a) < sem_ids.index(cid_c)
    assert sem_res.json()["results"][0]["lexical_score"] is None

    # 4. Structured filters: required_skills + education + certification exclude Bob
    filtered_res = client.post(
        "/api/v1/search/candidates",
        json={
            "query_text": "Backend",
            "required_skills": ["Python", "FastAPI"],
            "education_keyword": "Computer Science",
            "certification_keyword": "AWS",
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert filtered_res.status_code == 200
    filtered_ids = [r["candidate_id"] for r in filtered_res.json()["results"]]
    assert filtered_ids == [cid_a]

    # 5. Pagination boundaries
    page_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python", "limit": 1, "offset": 1},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert page_res.status_code == 200
    assert len(page_res.json()["results"]) == 1
    assert page_res.json()["results"][0]["rank"] == 2

    # 6. SearchRun audit record persisted
    runs = db_session.scalars(select(SearchRun)).all()
    assert len(runs) >= 5


def test_embedding_refresh_skip_fallback_and_resume_deletion(
    client: TestClient,
    db_session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RESUME_STORAGE_ROOT", str(tmp_path / "search_del_store"))
    get_settings.cache_clear()

    sample_tsv = Path(__file__).resolve().parent.parent / "data" / "onet_v29_sample.tsv"
    import_onet_tsv(db_session, sample_tsv)

    tag = uuid.uuid4().hex[:6]
    cand_csrf, cid, rid = _register_and_build_profile(
        client,
        f"del.{tag}@example.com",
        "Delta Search",
        [
            "Skills",
            "Python, FastAPI",
            "Work Experience",
            "API Engineer | Delta Corp | 2021 - 2024",
        ],
    )

    doc_before = db_session.scalar(
        select(CandidateSearchDocument).where(
            CandidateSearchDocument.candidate_id == uuid.UUID(cid)
        )
    )
    assert doc_before is not None
    hash_before = doc_before.content_hash

    # Re-syncing unchanged content skips re-embedding
    embed_calls = 0
    real_provider = sync_candidate_search_document.__globals__["get_embedding_provider"]()

    class _SpyProvider:
        provider_name = real_provider.provider_name
        model_name = real_provider.model_name
        model_version = real_provider.model_version
        dimension = real_provider.dimension

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            nonlocal embed_calls
            embed_calls += 1
            return real_provider.embed_texts(texts)

    monkeypatch.setattr("app.modules.search.indexer.get_embedding_provider", lambda: _SpyProvider())
    sync_candidate_search_document(db_session, candidate_id=uuid.UUID(cid))
    assert embed_calls == 0

    # Candidate corrects a skill -> search document refreshes
    prof = client.get("/api/v1/profiles/me", headers={"X-CSRF-Token": cand_csrf}).json()
    skill_id = prof["skills"][0]["id"]
    corr = client.post(
        f"/api/v1/profiles/skills/{skill_id}/correct",
        json={"action": "CORRECTED", "normalized_name": "Go", "reason": "Updated skill"},
        headers={"X-CSRF-Token": cand_csrf},
    )
    assert corr.status_code == 200
    assert embed_calls == 1
    db_session.expire_all()
    doc_after = db_session.scalar(
        select(CandidateSearchDocument).where(
            CandidateSearchDocument.candidate_id == uuid.UUID(cid)
        )
    )
    assert doc_after is not None
    assert doc_after.content_hash != hash_before
    assert "Go" in doc_after.weighted_skills_text

    # Embedding provider failure falls back gracefully to lexical search
    rec_csrf = _login_user(client, db_session, f"rec.fb.{tag}@example.com", RoleName.RECRUITER)

    class _BrokenProvider:
        provider_name = "broken"
        model_name = "broken-model"
        model_version = "0.0.1"
        dimension = 384

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            raise EmbeddingError("Provider offline")

    monkeypatch.setattr(
        "app.modules.search.service.get_embedding_provider", lambda: _BrokenProvider()
    )
    fb_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "FastAPI", "mode": "hybrid"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert fb_res.status_code == 200
    fb_body = fb_res.json()
    assert fb_body["semantic_available"] is False
    assert "unavailable" in fb_body["semantic_status"].lower()
    assert any(r["candidate_id"] == cid for r in fb_body["results"])

    # Log back in as candidate and delete the resume -> removes the search index entry
    cand_login = client.post(
        "/api/v1/auth/login",
        json={"email": f"del.{tag}@example.com", "password": "StrongPassword123!"},
    )
    assert cand_login.status_code == 200
    cand_csrf2 = cand_login.json()["csrf_token"]
    del_res = client.delete(f"/api/v1/resumes/{rid}", headers={"X-CSRF-Token": cand_csrf2})
    assert del_res.status_code == 204

    rec_csrf2 = _login_user(client, db_session, f"rec.fb.{tag}@example.com", RoleName.RECRUITER)
    after_del = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "FastAPI", "mode": "lexical"},
        headers={"X-CSRF-Token": rec_csrf2},
    )
    assert after_del.status_code == 200
    assert not any(r["candidate_id"] == cid for r in after_del.json()["results"])


def test_search_input_validation_rejects_empty_and_oversized_queries(
    client: TestClient,
    db_session: Session,
) -> None:
    rec_csrf = _login_user(
        client, db_session, f"rec.val.{uuid.uuid4().hex[:6]}@example.com", RoleName.RECRUITER
    )
    empty_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "   "},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert empty_res.status_code == 400

    too_long = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python " * 300},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert too_long.status_code == 400


def test_reranked_mode_weights_breakdown_and_missing_skills(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    _, cid_full, _ = _register_and_build_profile(
        client,
        f"full.{tag}@example.com",
        "Maya Full",
        [
            "Skills",
            "Python, FastAPI, PostgreSQL, Kubernetes",
            "Work Experience",
            "Senior Backend Engineer | CloudCo | 2021 - Present",
        ],
    )
    _, cid_partial, _ = _register_and_build_profile(
        client,
        f"part.{tag}@example.com",
        "Liam Partial",
        [
            "Skills",
            "Python, FastAPI, PostgreSQL",
            "Work Experience",
            "Backend Developer | AppCo | 2022 - Present",
        ],
    )

    rec_csrf = _login_user(client, db_session, f"rec.rr.{tag}@example.com", RoleName.RECRUITER)
    res = client.post(
        "/api/v1/search/candidates",
        json={
            "query_text": "Python FastAPI PostgreSQL Kubernetes",
            "mode": "reranked",
            "weights": {
                "w_lexical": 0.7,
                "w_semantic": 0.3,
                "w_skill_exact": 0.5,
                "w_skill_pref": 0.1,
                "w_provenance": 0.2,
                "w_experience": 0.1,
                "w_qualification": 0.1,
            },
        },
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["mode"] == "reranked"
    results = body["results"]
    ids = [r["candidate_id"] for r in results]
    assert cid_full in ids
    assert cid_partial in ids
    assert ids.index(cid_full) < ids.index(cid_partial)
    full_row = next(r for r in results if r["candidate_id"] == cid_full)
    partial_row = next(r for r in results if r["candidate_id"] == cid_partial)
    assert "exact_skill_component" in full_row["score_breakdown"]
    assert "provenance_component" in full_row["score_breakdown"]
    assert full_row["final_score"] >= partial_row["final_score"]
    assert full_row["provenance_summary"]
    assert "Kubernetes" in partial_row["missing_required_skills"]


def test_lexical_word_boundary_prevents_go_django_false_positive(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    _, cid_go, _ = _register_and_build_profile(
        client,
        f"go.{tag}@example.com",
        "Hannah Go",
        [
            "Skills",
            "Go, PostgreSQL, Docker",
            "Work Experience",
            "Systems Backend Engineer | NetCo | 2021 - Present",
        ],
    )
    _, cid_django, _ = _register_and_build_profile(
        client,
        f"django.{tag}@example.com",
        "Tariq Django",
        [
            "Skills",
            "Django, Python, PostgreSQL",
            "Work Experience",
            "Backend Developer | WebCo | 2021 - Present",
        ],
    )

    rec_csrf = _login_user(client, db_session, f"rec.wb.{tag}@example.com", RoleName.RECRUITER)
    res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Go developer with PostgreSQL", "mode": "lexical"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res.status_code == 200
    results = res.json()["results"]
    ids = [r["candidate_id"] for r in results]
    assert cid_go in ids
    go_row = next(r for r in results if r["candidate_id"] == cid_go)
    django_row = next((r for r in results if r["candidate_id"] == cid_django), None)
    if django_row is not None:
        assert ids.index(cid_go) < ids.index(cid_django)
        assert go_row["lexical_score"] > django_row["lexical_score"]


def test_provenance_weighting_ranks_verified_above_inferred(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.models.profiles import CandidateProfileEntry, CandidateSkill

    tag = uuid.uuid4().hex[:6]
    _, cid_verified, _ = _register_and_build_profile(
        client,
        f"ver.{tag}@example.com",
        "Priya Verified",
        ["Skills", "Python, FastAPI, PostgreSQL"],
    )
    _, cid_inferred, _ = _register_and_build_profile(
        client,
        f"inf.{tag}@example.com",
        "Alex Inferred",
        ["Skills", "Python, FastAPI, PostgreSQL"],
    )

    for sk in db_session.scalars(
        select(CandidateSkill).where(CandidateSkill.candidate_id == uuid.UUID(cid_verified))
    ).all():
        sk.review_status = "CONFIRMED"
    for ent in db_session.scalars(
        select(CandidateProfileEntry).where(
            CandidateProfileEntry.candidate_id == uuid.UUID(cid_verified)
        )
    ).all():
        ent.review_status = "CONFIRMED"

    for sk in db_session.scalars(
        select(CandidateSkill).where(CandidateSkill.candidate_id == uuid.UUID(cid_inferred))
    ).all():
        sk.evidence_type = "INFERRED"
        sk.review_status = "EXTRACTED"
    for ent in db_session.scalars(
        select(CandidateProfileEntry).where(
            CandidateProfileEntry.candidate_id == uuid.UUID(cid_inferred)
        )
    ).all():
        ent.review_status = "EXTRACTED"

    db_session.commit()
    sync_candidate_search_document(db_session, candidate_id=uuid.UUID(cid_verified))
    sync_candidate_search_document(db_session, candidate_id=uuid.UUID(cid_inferred))
    db_session.commit()

    rec_csrf = _login_user(client, db_session, f"rec.prov.{tag}@example.com", RoleName.RECRUITER)
    res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python FastAPI PostgreSQL", "mode": "reranked"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res.status_code == 200
    by_cid = {r["candidate_id"]: r for r in res.json()["results"]}
    assert by_cid[cid_verified]["rank"] < by_cid[cid_inferred]["rank"]
    assert (
        by_cid[cid_verified]["score_breakdown"]["provenance_component"]
        > by_cid[cid_inferred]["score_breakdown"]["provenance_component"]
    )


def test_counterfactual_invariance_and_no_match_safety(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    lines = [
        "Skills",
        "Python, FastAPI, PostgreSQL, Docker",
        "Work Experience",
        "Backend Developer | NorthStar Co | 2021 - 2024",
    ]
    _, cid_a, _ = _register_and_build_profile(
        client, f"cfa.{tag}@example.com", "Jordan Taylor", lines
    )
    _, cid_b, _ = _register_and_build_profile(
        client, f"cfb.{tag}@example.com", "Fatima Al-Mansoor", lines
    )

    rec_csrf = _login_user(client, db_session, f"rec.cf.{tag}@example.com", RoleName.RECRUITER)
    for mode in ("hybrid", "reranked"):
        res = client.post(
            "/api/v1/search/candidates",
            json={"query_text": "Python FastAPI PostgreSQL", "mode": mode},
            headers={"X-CSRF-Token": rec_csrf},
        )
        assert res.status_code == 200
        by_cid = {r["candidate_id"]: r for r in res.json()["results"]}
        assert by_cid[cid_a]["lexical_score"] == by_cid[cid_b]["lexical_score"]
        assert by_cid[cid_a]["semantic_score"] == by_cid[cid_b]["semantic_score"]
        assert by_cid[cid_a]["rrf_score"] == by_cid[cid_b]["rrf_score"]
        assert by_cid[cid_a]["final_score"] == by_cid[cid_b]["final_score"]
        assert by_cid[cid_a]["score_breakdown"] == by_cid[cid_b]["score_breakdown"]

    no_match = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "COBOL mainframe z/OS assembler", "mode": "lexical"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert no_match.status_code == 200
    assert no_match.json()["results"] == []


def test_generic_token_no_match_across_all_modes_and_no_fabricated_skills(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    _, cid_sys, _ = _register_and_build_profile(
        client,
        f"sys.{tag}@example.com",
        "Jordan Systems",
        [
            "Skills",
            "Python, FastAPI, PostgreSQL",
            "Work Experience",
            "Systems Backend Engineer | CloudScale Systems | 2021 - Present",
        ],
    )

    rec_csrf = _login_user(client, db_session, f"rec.nm.{tag}@example.com", RoleName.RECRUITER)
    for mode in ("lexical", "semantic", "hybrid", "reranked"):
        res = client.post(
            "/api/v1/search/candidates",
            json={"query_text": "COBOL mainframe z/OS systems programmer", "mode": mode},
            headers={"X-CSRF-Token": rec_csrf},
        )
        assert res.status_code == 200
        returned_ids = [r["candidate_id"] for r in res.json()["results"]]
        assert cid_sys not in returned_ids

    # Semantic-only retrieval must never manufacture matched skills
    sem_res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python FastAPI Kubernetes", "mode": "semantic"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert sem_res.status_code == 200
    for row in sem_res.json()["results"]:
        if row["candidate_id"] == cid_sys:
            matched_req_names = [s["normalized_name"] for s in row["matched_required_skills"]]
            assert "Kubernetes" not in matched_req_names
            assert "Kubernetes" in row["missing_required_skills"]


def test_sparse_profile_retrieval_without_fabricated_qualifications(
    client: TestClient,
    db_session: Session,
) -> None:
    tag = uuid.uuid4().hex[:6]
    _, cid_sparse, _ = _register_and_build_profile(
        client,
        f"sparse.{tag}@example.com",
        "Samir Sparse",
        ["Skills", "Python, PostgreSQL, Docker"],
    )

    rec_csrf = _login_user(client, db_session, f"rec.sp.{tag}@example.com", RoleName.RECRUITER)
    res = client.post(
        "/api/v1/search/candidates",
        json={"query_text": "Python and PostgreSQL developer", "mode": "reranked"},
        headers={"X-CSRF-Token": rec_csrf},
    )
    assert res.status_code == 200
    by_cid = {r["candidate_id"]: r for r in res.json()["results"]}
    assert cid_sparse in by_cid
    sparse_row = by_cid[cid_sparse]
    assert sparse_row["relevant_entries"] == []
    assert len(sparse_row["evidence_references"]) >= 1
    assert sparse_row["score_breakdown"]["qualification_component"] == 0.0
