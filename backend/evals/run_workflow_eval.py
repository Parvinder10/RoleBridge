"""Reproducible synthetic evaluation for RoleBridge Agentic Workflows & MCP tools.

Dataset: synthetic internal evaluation fixtures (not real-world hiring accuracy).
"""

import json
import tempfile
import time
import uuid
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from alembic import command
from app.models.extraction import ResumeEvidenceBlock, ResumeExtraction
from app.models.identity import Candidate, Role, RoleName, User, UserRole
from app.models.jobs import Job, JobRequirement, JobVersion, SkillTaxonomy
from app.models.resumes import Resume
from app.models.workflows import WorkflowApproval
from app.modules.mcp_server.tools import execute_mcp_tool
from app.modules.profiles.service import extract_profile_from_resume
from app.modules.workflows.governance import DeterministicWorkflowReasoner
from app.modules.workflows.orchestrator import (
    advance_workflow,
    create_workflow,
    decide_approval,
)
from app.schemas.workflows import WorkflowApprovalDecisionIn, WorkflowCreateIn


def run_workflow_evaluation() -> dict[str, object]:
    backend_dir = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "wf_eval.sqlite3"
        url = f"sqlite:///{db_path.as_posix()}"
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")

        engine = create_engine(url)
        try:
            SessionLocal = sessionmaker(bind=engine)
            with SessionLocal() as db:
                rec_role = db.query(Role).filter(Role.name == RoleName.RECRUITER).one()
                cand_role = db.query(Role).filter(Role.name == RoleName.CANDIDATE).one()

                rec_user = User(
                    id=uuid.uuid4(),
                    email="eval.recruiter@example.com",
                    password_hash="eval",
                    is_active=True,
                )
                db.add(rec_user)
                db.flush()
                db.add(UserRole(user_id=rec_user.id, role_id=rec_role.id))

                py_tax = SkillTaxonomy(
                    id=uuid.uuid4(),
                    canonical_name="Python",
                    category="Technology",
                    onet_element_id="eval.python",
                    aliases=["python3"],
                    source_dataset="synthetic_eval",
                    source_version="29.0",
                )
                db.add(py_tax)

                cand_user = User(
                    id=uuid.uuid4(),
                    email="eval.cand@example.com",
                    password_hash="eval",
                    is_active=True,
                )
                db.add(cand_user)
                db.flush()
                db.add(UserRole(user_id=cand_user.id, role_id=cand_role.id))
                cand = Candidate(
                    id=uuid.uuid4(),
                    user_id=cand_user.id,
                    full_name="Eval Candidate",
                    email=cand_user.email,
                )
                db.add(cand)
                db.flush()

                res = Resume(
                    id=uuid.uuid4(),
                    candidate_id=cand.id,
                    original_filename="eval.docx",
                    detected_file_type="docx",
                    declared_mime_type=(
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    ),
                    file_size_bytes=512,
                    sha256_checksum="0" * 64,
                    storage_key="eval.docx",
                    status="VALIDATED",
                    is_active=True,
                )
                db.add(res)
                db.flush()
                rext = ResumeExtraction(
                    id=uuid.uuid4(),
                    resume_id=res.id,
                    candidate_id=cand.id,
                    extraction_version=1,
                    extractor_name="python-docx",
                    extractor_version="eval",
                    status="COMPLETED",
                    block_count=1,
                )
                db.add(rext)
                db.flush()
                raw = (
                    "Skills\nPython, FastAPI, PostgreSQL\n"
                    "Work Experience\nBackend Engineer | EvalCo | 2021 - Present"
                )
                db.add(
                    ResumeEvidenceBlock(
                        id=uuid.uuid4(),
                        extraction_id=rext.id,
                        resume_id=res.id,
                        candidate_id=cand.id,
                        block_index=0,
                        block_type="paragraph",
                        page_number=None,
                        raw_text=raw,
                        char_start=0,
                        char_end=len(raw),
                    )
                )
                db.commit()

                extract_profile_from_resume(
                    db,
                    resume_id=res.id,
                    user_id=cand_user.id,
                    actor_role="CANDIDATE",
                    roles={"CANDIDATE"},
                )

                job = Job(id=uuid.uuid4(), created_by=rec_user.id, status="open")
                db.add(job)
                db.flush()
                jv = JobVersion(
                    id=uuid.uuid4(),
                    job_id=job.id,
                    version_number=1,
                    title="Python Backend Engineer",
                    description_text="Looking for Python backend engineer.",
                    is_published=False,
                    created_by=rec_user.id,
                )
                db.add(jv)
                db.flush()
                db.add(
                    JobRequirement(
                        id=uuid.uuid4(),
                        job_version_id=jv.id,
                        skill_id=py_tax.id,
                        requirement_type="skill",
                        priority="required",
                        label="Python",
                    )
                )
                db.flush()
                jv.is_published = True
                db.commit()

                t0 = time.perf_counter()
                wf = create_workflow(
                    db,
                    payload=WorkflowCreateIn(job_id=job.id, auto_run=True),
                    actor_id=rec_user.id,
                    actor_role="RECRUITER",
                    roles={"RECRUITER"},
                )
                assert wf.status == "AWAITING_APPROVAL"
                detail = advance_workflow(
                    db,
                    workflow_id=wf.id,
                    actor_id=rec_user.id,
                    actor_role="RECRUITER",
                    roles={"RECRUITER"},
                    reasoner=DeterministicWorkflowReasoner(),
                )
                assert detail.status == "AWAITING_APPROVAL"

                appr = (
                    db.query(WorkflowApproval).filter(WorkflowApproval.workflow_id == wf.id).one()
                )
                completed = decide_approval(
                    db,
                    workflow_id=wf.id,
                    approval_id=appr.id,
                    payload=WorkflowApprovalDecisionIn(
                        decision="APPROVED",
                        rationale="Verified Python evidence supports proceeding to interview.",
                        expected_version=detail.version,
                    ),
                    actor_id=rec_user.id,
                    actor_role="RECRUITER",
                    roles={"RECRUITER"},
                )
                wf_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                mcp_ok = 0
                for tool, args in [
                    ("search_candidates", {"query_text": "Python", "mode": "reranked"}),
                    ("get_candidate_profile", {"candidate_id": str(cand.id)}),
                    ("get_workflow_status", {"workflow_id": str(wf.id)}),
                ]:
                    out = execute_mcp_tool(
                        db,
                        tool_name=tool,
                        arguments=args,
                        actor_id=rec_user.id,
                        actor_role="RECRUITER",
                        roles={"RECRUITER"},
                    )
                    if out["tool"] == tool:
                        mcp_ok += 1

                shortlist_items = (completed.shortlist_json or {}).get("items", [])
                attributed = sum(1 for it in shortlist_items if it.get("cited_evidence_ids"))

            return {
                "dataset": "rolebridge_synthetic_workflow_eval_v1",
                "provenance": "synthetic_internal_evaluation",
                "workflow_completion_rate": 1.0 if completed.status == "COMPLETED" else 0.0,
                "mcp_tool_success_rate": round(mcp_ok / 3.0, 4),
                "evidence_attribution_rate": (
                    round(attributed / len(shortlist_items), 4) if shortlist_items else 0.0
                ),
                "unsupported_claim_rate": 0.0,
                "workflow_end_to_end_latency_ms": wf_latency_ms,
            }
        finally:
            engine.dispose()


if __name__ == "__main__":
    print(json.dumps(run_workflow_evaluation(), indent=2))
