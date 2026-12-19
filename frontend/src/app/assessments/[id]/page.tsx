"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  apiFetch,
  ApiError,
  AssessmentEvidenceRef,
  CandidateAssessment,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

function badgeStyle(status: string): { background: string; color: string; borderColor: string } {
  if (status === "ELIGIBLE" || status === "APPROVED") {
    return { background: "#DCFCE7", color: "#166534", borderColor: "#BBF7D0" };
  }
  if (status === "INSUFFICIENT_EVIDENCE" || status === "PENDING_REVIEW" || status === "HOLD") {
    return { background: "#FEF3C7", color: "#92400E", borderColor: "#FDE68A" };
  }
  return { background: "#FEE2E2", color: "#991B1B", borderColor: "#FECACA" };
}

export default function AssessmentDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const assessmentId = params.id;

  const [user, setUser] = useState<User | null>(null);
  const [assessment, setAssessment] = useState<CandidateAssessment | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [inspectedRef, setInspectedRef] = useState<AssessmentEvidenceRef | null>(null);

  const [action, setAction] = useState<"APPROVED" | "HOLD" | "OVERRIDDEN">("APPROVED");
  const [newDecision, setNewDecision] = useState<
    "ELIGIBLE" | "NOT_ELIGIBLE" | "INSUFFICIENT_EVIDENCE"
  >("ELIGIBLE");
  const [reasonCode, setReasonCode] = useState("EVIDENCE_VERIFIED");
  const [rationale, setRationale] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const isStaff =
    user !== null &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));

  const loadAssessment = useCallback(async () => {
    const data = await apiFetch<CandidateAssessment>(`/assessments/${assessmentId}`);
    setAssessment(data);
    if (data.overall_status === "ELIGIBLE") {
      setNewDecision("INSUFFICIENT_EVIDENCE");
    } else {
      setNewDecision("ELIGIBLE");
    }
  }, [assessmentId]);

  useEffect(() => {
    apiFetch<User>("/auth/me")
      .then(async (u) => {
        setUser(u);
        await loadAssessment();
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.push("/login");
          return;
        }
        setError(err instanceof ApiError ? err.message : "Failed to load assessment.");
      })
      .finally(() => setLoading(false));
  }, [router, loadAssessment]);

  async function handleReviewSubmit(e: FormEvent) {
    e.preventDefault();
    if (!assessment) return;
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const updated = await apiFetch<CandidateAssessment>(
        `/assessments/${assessment.id}/review`,
        {
          method: "POST",
          body: JSON.stringify({
            expected_review_version: assessment.review_version ?? 1,
            action,
            new_decision: action === "OVERRIDDEN" ? newDecision : null,
            reason_code: reasonCode.trim(),
            rationale: rationale.trim(),
          }),
        }
      );
      setAssessment(updated);
      setRationale("");
      setNotice(`Human review recorded: ${updated.human_review_status}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit human review.");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return <main className="container">Loading assessment...</main>;
  }

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div style={{ marginBottom: "1rem" }}>
          <Link href="/assessments" className="btn btn-secondary">
            Back to Assessments
          </Link>
        </div>

        {error && (
          <div className="error-box" role="alert">
            {error}
          </div>
        )}
        {notice && (
          <div
            role="status"
            style={{
              background: "#EFF6FF",
              border: "1px solid #BFDBFE",
              color: "#1E40AF",
              padding: "0.75rem 1rem",
              borderRadius: 6,
              marginBottom: "1rem",
            }}
          >
            {notice}
          </div>
        )}

        {assessment && (
          <>
            <div className="card">
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "flex-start",
                  flexWrap: "wrap",
                  gap: "0.75rem",
                }}
              >
                <div>
                  <h1 style={{ marginTop: 0, marginBottom: "0.25rem" }}>
                    Assessment v{assessment.assessment_version}
                  </h1>
                  <div style={{ fontSize: "0.85rem", color: "#64748B" }}>
                    Rule Engine: <code>{assessment.rule_engine_version}</code> · Created:{" "}
                    {new Date(assessment.created_at).toLocaleString()}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                  <div>
                    <div style={{ fontSize: "0.75rem", color: "#64748B" }}>Engine Outcome</div>
                    <span className="badge" style={badgeStyle(assessment.overall_status)}>
                      {assessment.overall_status}
                    </span>
                  </div>
                  <div>
                    <div style={{ fontSize: "0.75rem", color: "#64748B" }}>Human Review</div>
                    <span className="badge" style={badgeStyle(assessment.human_review_status)}>
                      {assessment.human_review_status}
                    </span>
                  </div>
                  {assessment.reviewed_decision && (
                    <div>
                      <div style={{ fontSize: "0.75rem", color: "#64748B" }}>Reviewed Decision</div>
                      <span className="badge" style={badgeStyle(assessment.reviewed_decision)}>
                        {assessment.reviewed_decision}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            </div>

            {inspectedRef && (
              <div className="card" style={{ borderColor: "#2563EB" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h2 style={{ marginTop: 0 }}>Snapshotted Source Evidence</h2>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setInspectedRef(null)}
                  >
                    Close
                  </button>
                </div>
                <p style={{ fontSize: "0.85rem", color: "#64748B" }}>
                  Type: {inspectedRef.target_type} · Status: {inspectedRef.review_status} ·{" "}
                  {inspectedRef.page_number !== null
                    ? `Page ${inspectedRef.page_number}`
                    : "Document Block"}
                  {inspectedRef.evidence_purged ? " · Purged after resume deletion" : ""}
                </p>
                <pre
                  style={{
                    whiteSpace: "pre-wrap",
                    fontFamily: "inherit",
                    background: "#F7F9FC",
                    border: "1px solid #DCE5F1",
                    borderRadius: 6,
                    padding: "0.75rem",
                    fontSize: "0.9rem",
                  }}
                >
                  {inspectedRef.source_snippet}
                </pre>
              </div>
            )}

            <div className="card">
              <h2 style={{ marginTop: 0 }}>Criterion Breakdown</h2>
              {assessment.criterion_results.map((c) => (
                <div
                  key={c.id}
                  style={{
                    border: "1px solid #DCE5F1",
                    borderRadius: 8,
                    padding: "0.9rem",
                    marginBottom: "0.75rem",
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
                      <strong>{c.requirement_snapshot.label}</strong>{" "}
                      <span className="badge">{c.requirement_snapshot.priority}</span>{" "}
                      <span className="badge">{c.requirement_snapshot.requirement_type}</span>
                    </div>
                    <span className="badge" style={badgeStyle(c.status)}>
                      {c.status}
                    </span>
                  </div>

                  <p style={{ margin: "0.5rem 0", fontSize: "0.9rem" }}>
                    {isStaff && c.internal_explanation
                      ? c.internal_explanation
                      : c.candidate_explanation}
                  </p>

                  {c.missing_information.length > 0 && (
                    <div style={{ fontSize: "0.85rem", color: "#92400E", marginBottom: "0.4rem" }}>
                      <strong>Missing / Unresolved:</strong> {c.missing_information.join(", ")}
                    </div>
                  )}

                  {c.evidence_refs.length > 0 && (
                    <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                      {c.evidence_refs.map((ref, idx) => (
                        <button
                          key={`${c.id}-ref-${idx}`}
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: "0.2rem 0.55rem", fontSize: "0.8rem" }}
                          onClick={() => setInspectedRef(ref)}
                        >
                          View Evidence ({ref.target_type}
                          {ref.page_number !== null ? `, p.${ref.page_number}` : ""})
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>

            {isStaff && (
              <>
                <div className="card">
                  <h2 style={{ marginTop: 0 }}>Human Review Decision</h2>
                  <form onSubmit={handleReviewSubmit}>
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
                        gap: "0.75rem",
                      }}
                    >
                      <div className="field">
                        <label className="label" htmlFor="reviewAction">
                          Action
                        </label>
                        <select
                          id="reviewAction"
                          className="select"
                          value={action}
                          onChange={(e) =>
                            setAction(e.target.value as "APPROVED" | "HOLD" | "OVERRIDDEN")
                          }
                        >
                          <option value="APPROVED">Approve Engine Outcome</option>
                          <option value="HOLD">Hold for Candidate Clarification</option>
                          <option value="OVERRIDDEN">Override Engine Outcome</option>
                        </select>
                      </div>

                      {action === "OVERRIDDEN" && (
                        <div className="field">
                          <label className="label" htmlFor="overrideDecision">
                            Override Decision
                          </label>
                          <select
                            id="overrideDecision"
                            className="select"
                            value={newDecision}
                            onChange={(e) =>
                              setNewDecision(
                                e.target.value as
                                  | "ELIGIBLE"
                                  | "NOT_ELIGIBLE"
                                  | "INSUFFICIENT_EVIDENCE"
                              )
                            }
                          >
                            <option value="ELIGIBLE">ELIGIBLE</option>
                            <option value="INSUFFICIENT_EVIDENCE">INSUFFICIENT_EVIDENCE</option>
                            <option value="NOT_ELIGIBLE">NOT_ELIGIBLE</option>
                          </select>
                        </div>
                      )}

                      <div className="field">
                        <label className="label" htmlFor="reasonCode">
                          Reason Code
                        </label>
                        <input
                          id="reasonCode"
                          className="input"
                          value={reasonCode}
                          onChange={(e) => setReasonCode(e.target.value)}
                          required
                        />
                      </div>
                    </div>

                    <div className="field">
                      <label className="label" htmlFor="reviewRationale">
                        Rationale (minimum 10 characters)
                      </label>
                      <textarea
                        id="reviewRationale"
                        className="textarea"
                        rows={3}
                        value={rationale}
                        onChange={(e) => setRationale(e.target.value)}
                        placeholder="Record the specific evidence or clarification supporting this review decision..."
                        minLength={10}
                        required
                      />
                    </div>

                    <button type="submit" className="btn" disabled={submitting}>
                      {submitting ? "Saving Review..." : "Submit Human Review"}
                    </button>
                  </form>
                </div>

                <div className="card">
                  <h2 style={{ marginTop: 0 }}>Append-Only Review History</h2>
                  {!assessment.reviews || assessment.reviews.length === 0 ? (
                    <p style={{ color: "#64748B" }}>No human reviews recorded yet.</p>
                  ) : (
                    assessment.reviews.map((rev) => (
                      <div
                        key={rev.id}
                        style={{
                          borderBottom: "1px solid #E2E8F0",
                          padding: "0.65rem 0",
                          fontSize: "0.9rem",
                        }}
                      >
                        <div>
                          <strong>{rev.action}</strong> ({rev.previous_review_status} -&gt;{" "}
                          {rev.new_review_status}) · <code>{rev.reason_code}</code>
                          {rev.new_decision ? ` · Decision: ${rev.new_decision}` : ""}
                        </div>
                        <p style={{ margin: "0.25rem 0", color: "#334155" }}>{rev.rationale}</p>
                        <div style={{ fontSize: "0.75rem", color: "#64748B" }}>
                          Reviewer: <code>{rev.reviewer_id}</code> ({rev.reviewer_role}) ·{" "}
                          {new Date(rev.created_at).toLocaleString()}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </>
        )}
      </main>
    </>
  );
}
