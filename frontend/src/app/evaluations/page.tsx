"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { NavBar } from "@/components/NavBar";
import {
  AiEvaluationDatasetItem,
  AiEvaluationRunItem,
  AiHumanFeedbackItem,
  ApiError,
  EvalType,
  FeedbackVerdict,
  MLOpsOverviewResponse,
  ModelInvocationLogItem,
  User,
  apiFetch,
  executeEvalRun,
  getMLOpsOverview,
  listAiFeedback,
  listEvalDatasets,
  listEvalRuns,
  listModelInvocations,
  probeModelProvider,
  reviewAiFeedback,
  submitAiFeedback,
} from "@/lib/api";

function fmtPct(v: unknown): string {
  if (typeof v !== "number") return "N/A";
  return `${Math.round(v * 1000) / 10}%`;
}

export default function EvaluationsPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [overview, setOverview] = useState<MLOpsOverviewResponse | null>(null);
  const [datasets, setDatasets] = useState<AiEvaluationDatasetItem[]>([]);
  const [runs, setRuns] = useState<AiEvaluationRunItem[]>([]);
  const [invocations, setInvocations] = useState<ModelInvocationLogItem[]>([]);
  const [feedbacks, setFeedbacks] = useState<AiHumanFeedbackItem[]>([]);

  const [selectedEvalType, setSelectedEvalType] = useState<EvalType>("retrieval");
  const [runningEval, setRunningEval] = useState(false);

  // Feedback form
  const [fbTargetType, setFbTargetType] = useState<
    "evaluation_run" | "workflow_summary" | "search_result" | "rag_output"
  >("evaluation_run");
  const [fbTargetId, setFbTargetId] = useState("search_benchmark_v1");
  const [fbVerdict, setFbVerdict] = useState<FeedbackVerdict>("NEEDS_CORRECTION");
  const [fbNote, setFbNote] = useState("");
  const [fbEvidenceIds, setFbEvidenceIds] = useState("");

  const loadAll = useCallback(async () => {
    setError(null);
    try {
      const me = await apiFetch<User>("/auth/me");
      setUser(me);
      if (
        !me.roles.includes("RECRUITER") &&
        !me.roles.includes("REVIEWER") &&
        !me.roles.includes("ADMIN")
      ) {
        setLoading(false);
        return;
      }
      const [ov, ds, rn, inv, fb] = await Promise.all([
        getMLOpsOverview(),
        listEvalDatasets(),
        listEvalRuns(),
        listModelInvocations(),
        listAiFeedback(),
      ]);
      setOverview(ov);
      setDatasets(ds);
      setRuns(rn);
      setInvocations(inv);
      setFeedbacks(fb);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof Error ? err.message : "Failed to load AI Evaluation dashboard.");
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

  async function handleExecuteRun() {
    setError(null);
    setNotice(null);
    setRunningEval(true);
    try {
      const matchingDs = datasets.find((d) => d.eval_type === selectedEvalType);
      const run = await executeEvalRun({
        eval_type: selectedEvalType,
        dataset_key: matchingDs?.dataset_key,
        dataset_version: matchingDs?.version,
      });
      setNotice(
        `Completed ${run.eval_type} evaluation (${run.source_kind.toUpperCase()} · ${run.dataset_key} v${run.dataset_version}) in ${run.duration_ms} ms.${run.regression_detected ? " REGRESSION DETECTED vs baseline." : ""}`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Evaluation execution failed.");
    } finally {
      setRunningEval(false);
    }
  }

  async function handleProbe(simulateFailure: boolean) {
    setError(null);
    setNotice(null);
    try {
      const res = await probeModelProvider({
        provider_key: "deterministic_local",
        simulate_failure: simulateFailure,
      });
      const tel = (res.telemetry || {}) as Record<string, unknown>;
      setNotice(
        `Provider probe status=${String(tel.status)} · fallback_used=${String(tel.fallback_used)} · model=${String(res.model_name)} v${String(res.model_version)}`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Provider probe failed.");
    }
  }

  async function handleFeedbackSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const ids = fbEvidenceIds
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await submitAiFeedback({
        target_type: fbTargetType,
        target_id: fbTargetId.trim(),
        verdict: fbVerdict,
        correction_note: fbNote.trim(),
        expected_evidence_ids: ids,
      });
      setNotice(
        `Submitted human feedback (${created.review_status}). Queued for human curation; no automatic model modification.`
      );
      setFbNote("");
      setFbEvidenceIds("");
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit feedback.");
    }
  }

  const isPrivileged =
    user &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));
  const canReviewFeedback =
    user && (user.roles.includes("REVIEWER") || user.roles.includes("ADMIN"));

  const latestRetrieval = overview?.latest_runs?.retrieval;
  const latestRag = overview?.latest_runs?.rag;
  const latestAgent = overview?.latest_runs?.agent;
  const modeComparisons = (latestRetrieval?.metrics_json?.mode_comparisons || {}) as Record<
    string,
    Record<string, number>
  >;

  return (
    <div style={{ minHeight: "100vh", background: "#0B1220", color: "#F8FAFC" }}>
      <NavBar user={user} />
      <main style={{ maxWidth: 1180, margin: "0 auto", padding: "1.25rem 1rem" }}>
        <div style={{ marginBottom: "1rem" }}>
          <h1 style={{ fontSize: "1.45rem", fontWeight: 700 }}>
            AI Evaluation & MLOps Observability
          </h1>
          <p style={{ color: "#94A3B8", fontSize: "0.88rem" }}>
            Reproducible retrieval, evidence-grounding (RAG), and agentic workflow benchmarks alongside provider health, PII-free model telemetry, and human-curated feedback.
          </p>
        </div>

        {loading && <p style={{ color: "#93C5FD" }}>Loading AI Evaluation & MLOps telemetry...</p>}

        {!loading && !isPrivileged && (
          <div style={{ background: "#3B1219", border: "1px solid #991B1B", padding: "1rem", borderRadius: 8 }}>
            Access restricted to Recruiter, Reviewer, and Admin roles.
          </div>
        )}

        {error && (
          <div role="alert" style={{ background: "#3B1219", border: "1px solid #991B1B", color: "#FECACA", padding: "0.65rem 1rem", borderRadius: 6, marginBottom: "0.9rem" }}>
            {error}
          </div>
        )}
        {notice && (
          <div style={{ background: "#0F2942", border: "1px solid #2563EB", color: "#DBEAFE", padding: "0.65rem 1rem", borderRadius: 6, marginBottom: "0.9rem" }}>
            {notice}
          </div>
        )}

        {isPrivileged && overview && (
          <div style={{ display: "grid", gap: "1.1rem" }}>
            {/* Top Quality & Telemetry Cards */}
            <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "0.85rem" }}>
              <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.95rem", borderRadius: 8 }}>
                <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Retrieval Quality (Reranked)</div>
                <div style={{ fontSize: "1.35rem", fontWeight: 700, marginTop: 2 }}>
                  {latestRetrieval ? `nDCG@10 ${fmtPct(latestRetrieval.metrics_json.ndcg_at_10)}` : "Not Run"}
                </div>
                <div style={{ color: "#CBD5E1", fontSize: "0.78rem", marginTop: 4 }}>
                  {latestRetrieval
                    ? `MRR: ${fmtPct(latestRetrieval.metrics_json.mrr)} · R@5: ${fmtPct(latestRetrieval.metrics_json.recall_at_5)} · [${latestRetrieval.source_kind.toUpperCase()}]`
                    : "Run retrieval benchmark below."}
                </div>
              </div>

              <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.95rem", borderRadius: 8 }}>
                <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>RAG Evidence Grounding</div>
                <div style={{ fontSize: "1.35rem", fontWeight: 700, marginTop: 2 }}>
                  {latestRag ? `Faithful ${fmtPct(latestRag.metrics_json.faithfulness_score)}` : "Not Run"}
                </div>
                <div style={{ color: "#CBD5E1", fontSize: "0.78rem", marginTop: 4 }}>
                  {latestRag
                    ? `Citations: ${fmtPct(latestRag.metrics_json.citation_correctness_rate)} · Unsupported: ${fmtPct(latestRag.metrics_json.unsupported_claim_rate)}`
                    : "Run RAG grounding suite below."}
                </div>
              </div>

              <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.95rem", borderRadius: 8 }}>
                <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Agent Workflow & MCP</div>
                <div style={{ fontSize: "1.35rem", fontWeight: 700, marginTop: 2 }}>
                  {latestAgent ? `Complete ${fmtPct(latestAgent.metrics_json.workflow_completion_rate)}` : "Not Run"}
                </div>
                <div style={{ color: "#CBD5E1", fontSize: "0.78rem", marginTop: 4 }}>
                  {latestAgent
                    ? `Approvals: ${fmtPct(latestAgent.metrics_json.approval_enforcement_rate)} · MCP: ${fmtPct(latestAgent.metrics_json.mcp_reliability_rate)} · Recovery: ${fmtPct(latestAgent.metrics_json.recovery_success_rate)}`
                    : "Run agent benchmark below."}
                </div>
              </div>

              <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.95rem", borderRadius: 8 }}>
                <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Model Telemetry & Governance</div>
                <div style={{ fontSize: "1.35rem", fontWeight: 700, marginTop: 2 }}>
                  {overview.telemetry_summary.total_invocations} calls
                </div>
                <div style={{ color: "#CBD5E1", fontSize: "0.78rem", marginTop: 4 }}>
                  Avg {overview.telemetry_summary.avg_latency_ms} ms · Fallback {fmtPct(overview.telemetry_summary.fallback_rate)} · Auto-train: OFF
                </div>
              </div>
            </section>

            {/* Reproducible Evaluation Runner & Datasets */}
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.75rem", alignItems: "center", marginBottom: "0.75rem" }}>
                <div>
                  <h2 style={{ fontSize: "1.05rem", fontWeight: 600 }}>Reproducible Benchmark Execution</h2>
                  <p style={{ color: "#94A3B8", fontSize: "0.8rem" }}>
                    All seeded benchmarks are explicitly labeled SYNTHETIC. Consecutive runs compare against the previous baseline to detect regressions.
                  </p>
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <select
                    aria-label="Evaluation Suite"
                    value={selectedEvalType}
                    onChange={(e) => setSelectedEvalType(e.target.value as EvalType)}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.45rem 0.65rem" }}
                  >
                    <option value="retrieval">Retrieval Quality (nDCG / MRR / P@K / R@K)</option>
                    <option value="rag">RAG Grounding & Guardrails</option>
                    <option value="agent">Agent Workflow, Checkpoints & MCP</option>
                  </select>
                  <button
                    type="button"
                    disabled={runningEval}
                    onClick={() => void handleExecuteRun()}
                    style={{ padding: "0.48rem 0.95rem", background: "#2563EB", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.86rem" }}
                  >
                    {runningEval ? "Running Benchmark..." : "Run Reproducible Evaluation"}
                  </button>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(290px, 1fr))", gap: "0.65rem", marginBottom: "0.85rem" }}>
                {datasets.map((ds) => (
                  <div key={ds.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.7rem", borderRadius: 6, fontSize: "0.82rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                      <strong>{ds.dataset_key} v{ds.version}</strong>
                      <span style={{ color: ds.source_kind === "real" ? "#86EFAC" : "#FCD34D" }}>
                        {ds.eval_type.toUpperCase()} · {ds.source_kind.toUpperCase()}
                      </span>
                    </div>
                    <div style={{ color: "#CBD5E1" }}>{ds.title}</div>
                    <div style={{ color: "#64748B", fontSize: "0.74rem", marginTop: 4 }}>
                      SHA256: {ds.content_hash.slice(0, 16)}...
                    </div>
                  </div>
                ))}
              </div>

              {Object.keys(modeComparisons).length > 0 && (
                <div style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.75rem", borderRadius: 6, marginBottom: "0.85rem", overflowX: "auto" }}>
                  <h3 style={{ fontSize: "0.9rem", fontWeight: 600, marginBottom: "0.45rem" }}>
                    Retrieval Ranking Mode Comparison ({latestRetrieval?.dataset_key} v{latestRetrieval?.dataset_version})
                  </h3>
                  <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.81rem" }}>
                    <thead>
                      <tr style={{ color: "#94A3B8", textAlign: "left", borderBottom: "1px solid #1E293B" }}>
                        <th style={{ padding: "0.35rem" }}>Mode</th>
                        <th style={{ padding: "0.35rem" }}>Precision@5</th>
                        <th style={{ padding: "0.35rem" }}>Recall@5</th>
                        <th style={{ padding: "0.35rem" }}>Recall@10</th>
                        <th style={{ padding: "0.35rem" }}>MRR</th>
                        <th style={{ padding: "0.35rem" }}>nDCG@5</th>
                        <th style={{ padding: "0.35rem" }}>nDCG@10</th>
                        <th style={{ padding: "0.35rem" }}>No-Match Acc</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(modeComparisons).map(([m, vals]) => (
                        <tr key={m} style={{ borderBottom: "1px solid #111C2C" }}>
                          <td style={{ padding: "0.35rem", fontWeight: 600 }}>{m}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.precision_at_5}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.recall_at_5}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.recall_at_10}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.mrr}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.ndcg_at_5}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.ndcg_at_10}</td>
                          <td style={{ padding: "0.35rem" }}>{vals.no_match_accuracy}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div>
                <h3 style={{ fontSize: "0.9rem", fontWeight: 600, marginBottom: "0.45rem" }}>
                  Evaluation Run History ({runs.length})
                </h3>
                {runs.length === 0 ? (
                  <p style={{ color: "#94A3B8", fontSize: "0.84rem" }}>No evaluation runs recorded yet.</p>
                ) : (
                  <div style={{ display: "grid", gap: "0.45rem" }}>
                    {runs.slice(0, 10).map((r) => (
                      <div key={r.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.65rem", borderRadius: 6, fontSize: "0.82rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                          <strong>
                            {r.eval_type.toUpperCase()} · {r.dataset_key} v{r.dataset_version} ({r.source_kind.toUpperCase()}) · {r.model_provider}/{r.model_name}
                          </strong>
                          <span style={{ color: r.regression_detected ? "#FCA5A5" : "#86EFAC" }}>
                            {r.regression_detected ? "REGRESSION DETECTED" : "BASELINE OK"} · {r.duration_ms} ms
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* Provider Management & Invocation Telemetry */}
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.7rem" }}>
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600 }}>Model Provider Registry & Failure Isolation</h2>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  <button
                    type="button"
                    onClick={() => void handleProbe(false)}
                    style={{ padding: "0.35rem 0.75rem", background: "#1E293B", color: "#93C5FD", border: "1px solid #334155", borderRadius: 6, cursor: "pointer", fontSize: "0.82rem" }}
                  >
                    Probe Active Provider
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleProbe(true)}
                    style={{ padding: "0.35rem 0.75rem", background: "#3B1219", color: "#FECACA", border: "1px solid #991B1B", borderRadius: 6, cursor: "pointer", fontSize: "0.82rem" }}
                  >
                    Test Timeout Fallback Isolation
                  </button>
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "0.65rem", marginBottom: "0.85rem" }}>
                {overview.providers.map((p) => (
                  <div key={p.provider_key} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.7rem", borderRadius: 6, fontSize: "0.82rem" }}>
                    <div style={{ display: "flex", justifyContent: "space-between" }}>
                      <strong>{p.provider_key}</strong>
                      <span style={{ color: p.configured ? "#86EFAC" : "#FCD34D" }}>
                        {p.configured ? "CONFIGURED" : "UNCONFIGURED"}
                      </span>
                    </div>
                    <div style={{ color: "#CBD5E1", marginTop: 3 }}>
                      Model: {p.model_name} v{p.model_version}
                    </div>
                    <div style={{ color: "#94A3B8", fontSize: "0.76rem", marginTop: 3 }}>
                      Calls: {p.recent_invocations} · Fallback: {fmtPct(p.recent_fallback_rate)} · Pricing: {p.pricing_configured ? "Configured" : "Not configured"}
                    </div>
                  </div>
                ))}
              </div>

              <h3 style={{ fontSize: "0.9rem", fontWeight: 600, marginBottom: "0.45rem" }}>
                Recent PII-Free Invocation Telemetry ({invocations.length})
              </h3>
              {invocations.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.84rem" }}>No model invocations logged yet.</p>
              ) : (
                <div style={{ display: "grid", gap: "0.4rem" }}>
                  {invocations.slice(0, 8).map((iv) => (
                    <div key={iv.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.55rem", borderRadius: 6, fontSize: "0.8rem", display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                      <span>
                        <strong>{iv.operation_type}</strong> · {iv.provider_key} ({iv.model_name} v{iv.model_version})
                      </span>
                      <span style={{ color: iv.fallback_used ? "#FCD34D" : "#86EFAC" }}>
                        {iv.status} · {iv.latency_ms} ms · {iv.prompt_tokens}/{iv.completion_tokens} tok · Cost: {iv.estimated_cost_usd !== null ? `$${iv.estimated_cost_usd}` : "N/A"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Human Feedback & Evidence Correction Loop */}
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.35rem" }}>
                Human Reviewer Feedback & Correction Loop
              </h2>
              <p style={{ color: "#94A3B8", fontSize: "0.8rem", marginBottom: "0.7rem" }}>
                {overview.governance_note}
              </p>

              <form onSubmit={handleFeedbackSubmit} style={{ display: "grid", gap: "0.6rem", marginBottom: "0.85rem" }}>
                <div style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap" }}>
                  <select
                    aria-label="Feedback Target Type"
                    value={fbTargetType}
                    onChange={(e) => setFbTargetType(e.target.value as typeof fbTargetType)}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                  >
                    <option value="evaluation_run">evaluation_run</option>
                    <option value="workflow_summary">workflow_summary</option>
                    <option value="search_result">search_result</option>
                    <option value="rag_output">rag_output</option>
                  </select>
                  <input
                    aria-label="Feedback Target ID"
                    value={fbTargetId}
                    onChange={(e) => setFbTargetId(e.target.value)}
                    placeholder="Target ID / benchmark key"
                    required
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem", minWidth: 200 }}
                  />
                  <select
                    aria-label="Feedback Verdict"
                    value={fbVerdict}
                    onChange={(e) => setFbVerdict(e.target.value as FeedbackVerdict)}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                  >
                    <option value="NEEDS_CORRECTION">NEEDS_CORRECTION</option>
                    <option value="UNSUPPORTED_CLAIM">UNSUPPORTED_CLAIM</option>
                    <option value="MISSING_EVIDENCE">MISSING_EVIDENCE</option>
                    <option value="RANKING_MISMATCH">RANKING_MISMATCH</option>
                    <option value="INACCURATE">INACCURATE</option>
                    <option value="HELPFUL">HELPFUL</option>
                  </select>
                  <input
                    aria-label="Expected Evidence IDs"
                    value={fbEvidenceIds}
                    onChange={(e) => setFbEvidenceIds(e.target.value)}
                    placeholder="Expected evidence IDs (comma-separated, optional)"
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem", flex: 1, minWidth: 200 }}
                  />
                </div>
                <div style={{ display: "flex", gap: "0.55rem" }}>
                  <input
                    aria-label="Feedback Correction Note"
                    value={fbNote}
                    onChange={(e) => setFbNote(e.target.value)}
                    placeholder="Describe discrepancy, missing evidence, or ranking issue..."
                    required
                    minLength={5}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.45rem 0.65rem", flex: 1 }}
                  />
                  <button
                    type="submit"
                    style={{ padding: "0.45rem 0.9rem", background: "#2563EB", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.86rem" }}
                  >
                    Submit Feedback
                  </button>
                </div>
              </form>

              {feedbacks.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.84rem" }}>No feedback items recorded yet.</p>
              ) : (
                <div style={{ display: "grid", gap: "0.45rem" }}>
                  {feedbacks.map((f) => (
                    <div key={f.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.65rem", borderRadius: 6, fontSize: "0.82rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                        <strong>
                          [{f.verdict}] {f.target_type}:{f.target_id}
                        </strong>
                        <div style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                          <span style={{ color: f.review_status === "PENDING_REVIEW" ? "#FCD34D" : "#86EFAC" }}>
                            {f.review_status}
                          </span>
                          {canReviewFeedback && f.review_status === "PENDING_REVIEW" && (
                            <>
                              <button
                                type="button"
                                onClick={() => void reviewAiFeedback(f.id, "ACKNOWLEDGED").then(loadAll)}
                                style={{ padding: "0.2rem 0.55rem", background: "#1E293B", color: "#86EFAC", border: "1px solid #334155", borderRadius: 4, cursor: "pointer" }}
                              >
                                Acknowledge
                              </button>
                              <button
                                type="button"
                                onClick={() => void reviewAiFeedback(f.id, "APPLIED_TO_BENCHMARK").then(loadAll)}
                                style={{ padding: "0.2rem 0.55rem", background: "#0F2942", color: "#93C5FD", border: "1px solid #2563EB", borderRadius: 4, cursor: "pointer" }}
                              >
                                Apply to Benchmark
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                      <div style={{ color: "#CBD5E1", marginTop: 4 }}>{f.correction_note}</div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
