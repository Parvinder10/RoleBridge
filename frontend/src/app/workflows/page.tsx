"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  Job,
  McpStatusResponse,
  TalentWorkflowDetailResponse,
  TalentWorkflowItem,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function WorkflowsPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [jobs, setJobs] = useState<Job[]>([]);
  const [workflows, setWorkflows] = useState<TalentWorkflowItem[]>([]);
  const [selectedDetail, setSelectedDetail] = useState<TalentWorkflowDetailResponse | null>(null);
  const [mcpStatus, setMcpStatus] = useState<McpStatusResponse | null>(null);

  // Create form
  const [selectedJobId, setSelectedJobId] = useState("");
  const [title, setTitle] = useState("");
  const [searchMode, setSearchMode] = useState<"reranked" | "hybrid" | "lexical" | "semantic">(
    "reranked"
  );
  const [topK, setTopK] = useState(5);
  const [requireApproval, setRequireApproval] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  // Approval decision
  const [approvalDecision, setApprovalDecision] = useState<
    "APPROVED" | "REJECTED" | "EVIDENCE_REQUESTED"
  >("APPROVED");
  const [approvalRationale, setApprovalRationale] = useState("");

  const loadAll = useCallback(async () => {
    setError(null);
    try {
      const [me, jobList, wfList, mcp] = await Promise.all([
        apiFetch<User>("/auth/me"),
        apiFetch<Job[]>("/jobs"),
        apiFetch<TalentWorkflowItem[]>("/workflows"),
        apiFetch<McpStatusResponse>("/workflows/mcp/status"),
      ]);
      setUser(me);
      const publishedJobs = jobList.filter((j) => j.published_version !== null);
      setJobs(publishedJobs);
      if (publishedJobs.length > 0) {
        setSelectedJobId((prev) => prev || publishedJobs[0].id);
      }
      setWorkflows(wfList);
      setMcpStatus(mcp);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      } else {
        setError(err instanceof Error ? err.message : "Failed to load workflows.");
      }
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => {
      if (active) {
        return loadAll();
      }
      return undefined;
    });
    return () => {
      active = false;
    };
  }, [loadAll]);

  async function loadDetail(wfId: string) {
    setError(null);
    try {
      const detail = await apiFetch<TalentWorkflowDetailResponse>(`/workflows/${wfId}`);
      setSelectedDetail(detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load workflow detail.");
    }
  }

  async function handleCreateWorkflow(e: FormEvent) {
    e.preventDefault();
    if (!selectedJobId) {
      setError("Select a published job first.");
      return;
    }
    setError(null);
    setStatusMsg(null);
    setSubmitting(true);
    try {
      const created = await apiFetch<TalentWorkflowItem>("/workflows", {
        method: "POST",
        body: JSON.stringify({
          job_id: selectedJobId,
          title: title.trim() || null,
          search_mode: searchMode,
          top_k: topK,
          require_human_approval: requireApproval,
          auto_run: true,
        }),
      });
      setTitle("");
      setStatusMsg(`Workflow created and executed to status: ${created.status}.`);
      await loadAll();
      await loadDetail(created.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create workflow.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleAction(wfId: string, action: "run" | "pause" | "resume" | "cancel" | "retry") {
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await apiFetch<TalentWorkflowItem>(`/workflows/${wfId}/${action}`, {
        method: "POST",
      });
      setStatusMsg(`Workflow ${action} completed: ${updated.status}.`);
      await loadAll();
      await loadDetail(wfId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Failed to ${action} workflow.`);
    }
  }

  async function handleApprovalSubmit(e: FormEvent, wfId: string, approvalId: string, version: number) {
    e.preventDefault();
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await apiFetch<TalentWorkflowItem>(
        `/workflows/${wfId}/approvals/${approvalId}/decide`,
        {
          method: "POST",
          body: JSON.stringify({
            decision: approvalDecision,
            rationale: approvalRationale,
            expected_version: version,
          }),
        }
      );
      setApprovalRationale("");
      setStatusMsg(`Approval recorded (${approvalDecision}); workflow status: ${updated.status}.`);
      await loadAll();
      await loadDetail(wfId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to record approval decision.");
    }
  }

  if (loading) {
    return <main className="container">Loading...</main>;
  }

  const isPrivileged =
    user &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Agentic Recruitment Workflows & MCP</h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            Persistent, evidence-grounded recruitment pipelines with deterministic assessment,
            shortlist recommendations, human approval gates, and auditable MCP tool execution.
          </p>

          {error && (
            <div className="error-box" role="alert">
              {error}
            </div>
          )}
          {statusMsg && (
            <div
              role="status"
              style={{
                background: "#ECFDF5",
                border: "1px solid #A7F3D0",
                color: "#065F46",
                padding: "0.65rem 0.9rem",
                borderRadius: 6,
                marginBottom: "1rem",
              }}
            >
              {statusMsg}
            </div>
          )}

          {!isPrivileged ? (
            <p style={{ color: "#92400E" }}>
              Recruiter, Reviewer, or Admin role required to manage recruitment workflows.
            </p>
          ) : (
            <form onSubmit={handleCreateWorkflow}>
              <h2 style={{ marginTop: 0 }}>Start Recruitment Workflow</h2>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
                  gap: "0.75rem",
                }}
              >
                <div className="field">
                  <label className="label" htmlFor="wfJob">
                    Published Job
                  </label>
                  <select
                    id="wfJob"
                    className="select"
                    value={selectedJobId}
                    onChange={(e) => setSelectedJobId(e.target.value)}
                  >
                    {jobs.length === 0 && <option value="">No published jobs available</option>}
                    {jobs.map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.published_version?.title} (v{j.published_version?.version_number})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label className="label" htmlFor="wfTitle">
                    Workflow Title (optional)
                  </label>
                  <input
                    id="wfTitle"
                    className="input"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Q1 Backend Hiring Pipeline"
                  />
                </div>
                <div className="field">
                  <label className="label" htmlFor="wfSearchMode">
                    Discovery Mode
                  </label>
                  <select
                    id="wfSearchMode"
                    className="select"
                    value={searchMode}
                    onChange={(e) =>
                      setSearchMode(
                        e.target.value as "reranked" | "hybrid" | "lexical" | "semantic"
                      )
                    }
                  >
                    <option value="reranked">reranked</option>
                    <option value="hybrid">hybrid</option>
                    <option value="lexical">lexical</option>
                    <option value="semantic">semantic</option>
                  </select>
                </div>
                <div className="field">
                  <label className="label" htmlFor="wfTopK">
                    Top Candidates
                  </label>
                  <input
                    id="wfTopK"
                    type="number"
                    min={1}
                    max={20}
                    className="input"
                    value={topK}
                    onChange={(e) => setTopK(Number(e.target.value) || 5)}
                  />
                </div>
              </div>
              <label
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  marginBottom: "0.85rem",
                  fontSize: "0.9rem",
                }}
              >
                <input
                  type="checkbox"
                  checked={requireApproval}
                  onChange={(e) => setRequireApproval(e.target.checked)}
                />
                Require human shortlist approval before interview planning
              </label>
              <button type="submit" className="btn" disabled={submitting || jobs.length === 0}>
                {submitting ? "Running Workflow..." : "Create & Run Workflow"}
              </button>
            </form>
          )}
        </div>

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Workflow Executions ({workflows.length})</h2>
          {workflows.length === 0 ? (
            <p style={{ color: "#64748B" }}>No workflow executions yet.</p>
          ) : (
            workflows.map((wf) => (
              <div
                key={wf.id}
                style={{
                  border: "1px solid #DCE5F1",
                  borderRadius: 6,
                  padding: "0.85rem",
                  marginBottom: "0.65rem",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    flexWrap: "wrap",
                    gap: "0.5rem",
                  }}
                >
                  <div>
                    <strong>{wf.title}</strong>{" "}
                    <span className="badge">{wf.status}</span>{" "}
                    <span className="badge">Step: {wf.current_step}</span>
                    <div style={{ fontSize: "0.8rem", color: "#64748B", marginTop: "0.2rem" }}>
                      ID: <code>{wf.id}</code> · Version: {wf.version}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => loadDetail(wf.id)}
                  >
                    Inspect Execution
                  </button>
                </div>
              </div>
            ))
          )}
        </div>

        {selectedDetail && (
          <div className="card" style={{ borderColor: "#2563EB" }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "0.5rem",
              }}
            >
              <h2 style={{ marginTop: 0 }}>Execution Detail: {selectedDetail.workflow.title}</h2>
              <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => handleAction(selectedDetail.workflow.id, "run")}
                >
                  Run / Advance
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => handleAction(selectedDetail.workflow.id, "pause")}
                >
                  Pause
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => handleAction(selectedDetail.workflow.id, "resume")}
                >
                  Resume
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => handleAction(selectedDetail.workflow.id, "retry")}
                >
                  Retry
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => handleAction(selectedDetail.workflow.id, "cancel")}
                >
                  Cancel
                </button>
              </div>
            </div>

            <h3>Step Checkpoints</h3>
            <div style={{ display: "grid", gap: "0.45rem", marginBottom: "1rem" }}>
              {selectedDetail.steps.map((st) => (
                <div
                  key={st.id}
                  style={{
                    border: "1px solid #E2E8F0",
                    borderRadius: 6,
                    padding: "0.55rem 0.75rem",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                  }}
                >
                  <div>
                    <strong>
                      {st.step_index + 1}. {st.step_name}
                    </strong>{" "}
                    <span className="badge">{st.status}</span>
                    {st.error_message && (
                      <div style={{ fontSize: "0.8rem", color: "#B91C1C" }}>
                        {st.error_message}
                      </div>
                    )}
                  </div>
                  <span style={{ fontSize: "0.8rem", color: "#64748B" }}>
                    Attempt {st.attempt}
                    {st.latency_ms !== null ? ` · ${st.latency_ms} ms` : ""}
                  </span>
                </div>
              ))}
            </div>

            {(selectedDetail.workflow.shortlist_json?.items?.length ?? 0) > 0 && (
              <>
                <h3>Shortlist Recommendations</h3>
                {selectedDetail.workflow.shortlist_json.items?.map((item) => (
                  <div
                    key={item.candidate_id}
                    style={{
                      background: "#F8FAFC",
                      border: "1px solid #DCE5F1",
                      borderRadius: 6,
                      padding: "0.65rem",
                      marginBottom: "0.5rem",
                      fontSize: "0.88rem",
                    }}
                  >
                    <strong>Candidate:</strong> <code>{item.candidate_id}</code> ·{" "}
                    <span className="badge">{item.eligibility_status}</span>
                    {item.summary && <div style={{ marginTop: "0.25rem" }}>{item.summary}</div>}
                    {(item.missing_requirements?.length ?? 0) > 0 && (
                      <div style={{ color: "#92400E", marginTop: "0.2rem" }}>
                        Missing: {item.missing_requirements?.join(", ")}
                      </div>
                    )}
                  </div>
                ))}
              </>
            )}

            <h3>Human Approval Queue</h3>
            {selectedDetail.approvals.map((ap) => (
              <div
                key={ap.id}
                style={{
                  border: "1px solid #CBD5E1",
                  borderRadius: 6,
                  padding: "0.75rem",
                  marginBottom: "0.65rem",
                }}
              >
                <strong>{ap.action_type}</strong> · <span className="badge">{ap.status}</span>
                {ap.rationale && (
                  <div style={{ fontSize: "0.85rem", color: "#334155", marginTop: "0.25rem" }}>
                    Rationale: {ap.rationale}
                  </div>
                )}
                {ap.status === "PENDING" && (
                  <form
                    onSubmit={(e) =>
                      handleApprovalSubmit(
                        e,
                        selectedDetail.workflow.id,
                        ap.id,
                        selectedDetail.workflow.version
                      )
                    }
                    style={{ marginTop: "0.65rem" }}
                  >
                    <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                      <select
                        className="select"
                        aria-label="Approval Decision"
                        value={approvalDecision}
                        onChange={(e) =>
                          setApprovalDecision(
                            e.target.value as "APPROVED" | "REJECTED" | "EVIDENCE_REQUESTED"
                          )
                        }
                      >
                        <option value="APPROVED">APPROVED</option>
                        <option value="EVIDENCE_REQUESTED">EVIDENCE_REQUESTED</option>
                        <option value="REJECTED">REJECTED</option>
                      </select>
                      <input
                        className="input"
                        style={{ flex: 1, minWidth: 220 }}
                        value={approvalRationale}
                        onChange={(e) => setApprovalRationale(e.target.value)}
                        placeholder="Reviewer rationale (min 10 chars)"
                        required
                        minLength={10}
                      />
                      <button type="submit" className="btn">
                        Submit Approval Decision
                      </button>
                    </div>
                  </form>
                )}
              </div>
            ))}

            {selectedDetail.workflow.interview_plan_json?.rubric_principle && (
              <>
                <h3>Structured Interview Plan</h3>
                <p style={{ fontSize: "0.85rem", color: "#475569" }}>
                  {selectedDetail.workflow.interview_plan_json.rubric_principle}
                </p>
                {(selectedDetail.workflow.interview_plan_json.candidate_plans?.length ?? 0) ===
                0 ? (
                  <p style={{ fontSize: "0.85rem", color: "#64748B" }}>
                    No shortlisted candidates matched discovery filters for this run.
                  </p>
                ) : (
                  selectedDetail.workflow.interview_plan_json.candidate_plans?.map((cp) => (
                    <div
                      key={cp.candidate_id}
                      style={{
                        border: "1px solid #DCE5F1",
                        borderRadius: 6,
                        padding: "0.6rem",
                        marginBottom: "0.45rem",
                        fontSize: "0.85rem",
                      }}
                    >
                      <strong>Candidate:</strong> <code>{cp.candidate_id}</code>
                      <ul style={{ margin: "0.25rem 0 0 1.2rem" }}>
                        {cp.evidence_gap_questions?.map((q, i) => (
                          <li key={i}>{q}</li>
                        ))}
                      </ul>
                    </div>
                  ))
                )}
              </>
            )}
          </div>
        )}

        {mcpStatus && (
          <div className="card">
            <h2 style={{ marginTop: 0 }}>MCP Server & Tool Catalog</h2>
            <p style={{ fontSize: "0.88rem", color: "#475569" }}>
              SDK: <strong>{mcpStatus.sdk_name}</strong> ({mcpStatus.sdk_version}) · Protocol:{" "}
              <code>{mcpStatus.protocol_version}</code> · Transports:{" "}
              {mcpStatus.transports.join(", ")}
            </p>
            <div style={{ display: "grid", gap: "0.4rem" }}>
              {mcpStatus.tools.map((t) => (
                <div
                  key={t.name}
                  style={{
                    border: "1px solid #E2E8F0",
                    borderRadius: 6,
                    padding: "0.5rem 0.75rem",
                    fontSize: "0.85rem",
                  }}
                >
                  <code>{t.name}</code>{" "}
                  <span className="badge">{t.is_write_tool ? "state-changing" : "read-only"}</span>
                  {t.requires_human_approval && (
                    <span className="badge" style={{ marginLeft: "0.25rem" }}>
                      approval-gated
                    </span>
                  )}
                  <div style={{ color: "#475569", marginTop: "0.15rem" }}>{t.description}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </main>
    </>
  );
}
