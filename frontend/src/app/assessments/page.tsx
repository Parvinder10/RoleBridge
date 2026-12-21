"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { apiFetch, ApiError, CandidateAssessment, Job, User } from "@/lib/api";
import { NavBar } from "@/components/NavBar";

function statusBadgeStyle(status: string): { background: string; color: string; borderColor: string } {
  if (status === "ELIGIBLE" || status === "APPROVED") {
    return { background: "#DCFCE7", color: "#166534", borderColor: "#BBF7D0" };
  }
  if (status === "INSUFFICIENT_EVIDENCE" || status === "PENDING_REVIEW" || status === "HOLD") {
    return { background: "#FEF3C7", color: "#92400E", borderColor: "#FDE68A" };
  }
  return { background: "#FEE2E2", color: "#991B1B", borderColor: "#FECACA" };
}

export default function AssessmentsPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [assessments, setAssessments] = useState<CandidateAssessment[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [jobVersionId, setJobVersionId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [forceRun, setForceRun] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const isStaff =
    user !== null &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));

  const loadData = useCallback(async (u: User) => {
    const staff =
      u.roles.includes("RECRUITER") ||
      u.roles.includes("REVIEWER") ||
      u.roles.includes("ADMIN");
    if (staff) {
      const [list, jobList] = await Promise.all([
        apiFetch<CandidateAssessment[]>("/assessments?limit=50"),
        apiFetch<Job[]>("/jobs"),
      ]);
      setAssessments(list);
      setJobs(jobList);
      setJobVersionId((prev) => {
        if (prev) return prev;
        const firstPub = jobList.find((j) => j.published_version !== null)?.published_version;
        return firstPub ? firstPub.id : "";
      });
    } else {
      const mine = await apiFetch<CandidateAssessment[]>("/assessments/me?limit=50");
      setAssessments(mine);
    }
  }, []);

  useEffect(() => {
    let active = true;
    const params = new URLSearchParams(window.location.search);
    const qCand = params.get("candidate_id");
    const qJobVer = params.get("job_version_id");

    apiFetch<User>("/auth/me")
      .then(async (u) => {
        if (!active) return;
        if (qCand) setCandidateId(qCand);
        if (qJobVer) setJobVersionId(qJobVer);
        setUser(u);
        await loadData(u);
      })
      .catch(() => {
        if (active) router.push("/login");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [router, loadData]);

  async function handleEvaluate(e: FormEvent) {
    e.preventDefault();
    if (!user) return;
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const created = await apiFetch<CandidateAssessment>("/assessments/evaluate", {
        method: "POST",
        body: JSON.stringify({
          job_version_id: jobVersionId.trim(),
          candidate_id: candidateId.trim(),
          force: forceRun,
        }),
      });
      setNotice(
        created.idempotent_reused
          ? `Reused existing assessment v${created.assessment_version} (${created.overall_status}).`
          : `Created assessment v${created.assessment_version} (${created.overall_status}).`
      );
      await loadData(user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to evaluate candidate.");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return <main className="container">Loading assessments...</main>;
  }

  const publishedVersions = jobs
    .filter((j) => j.published_version !== null)
    .map((j) => ({
      id: j.published_version!.id,
      label: `${j.published_version!.title} · v${j.published_version!.version_number}`,
    }));

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>
            {isStaff ? "Candidate Eligibility Assessments" : "My Eligibility Assessments"}
          </h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            {isStaff
              ? "Deterministic, evidence-linked requirement checks against published job versions. Missing resume evidence produces INSUFFICIENT_EVIDENCE rather than automatic rejection; human review is required for final decisions."
              : "Read-only summary of your requirement evaluations and any missing resume evidence."}
          </p>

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

          {isStaff && (
            <form onSubmit={handleEvaluate} style={{ marginTop: "1rem" }}>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))",
                  gap: "0.75rem",
                }}
              >
                <div className="field">
                  <label className="label" htmlFor="evalJobVersion">
                    Published Job Version
                  </label>
                  <select
                    id="evalJobVersion"
                    className="select"
                    value={jobVersionId}
                    onChange={(e) => setJobVersionId(e.target.value)}
                    required
                  >
                    <option value="">Select a published job version...</option>
                    {publishedVersions.map((pv) => (
                      <option key={pv.id} value={pv.id}>
                        {pv.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field">
                  <label className="label" htmlFor="evalCandidateId">
                    Candidate ID (UUID)
                  </label>
                  <input
                    id="evalCandidateId"
                    className="input"
                    value={candidateId}
                    onChange={(e) => setCandidateId(e.target.value)}
                    placeholder="Paste candidate UUID from Search"
                    required
                  />
                </div>
              </div>

              <div style={{ display: "flex", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
                <label style={{ display: "flex", alignItems: "center", gap: "0.4rem", fontSize: "0.9rem" }}>
                  <input
                    type="checkbox"
                    checked={forceRun}
                    onChange={(e) => setForceRun(e.target.checked)}
                  />
                  Force new assessment version
                </label>
                <button type="submit" className="btn" disabled={submitting}>
                  {submitting ? "Evaluating..." : "Evaluate Eligibility"}
                </button>
              </div>
            </form>
          )}
        </div>

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Assessment History</h2>
          {assessments.length === 0 ? (
            <p style={{ color: "#64748B" }}>No assessments recorded yet.</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.9rem" }}>
                <thead>
                  <tr style={{ borderBottom: "1px solid #DCE5F1", textAlign: "left" }}>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Version</th>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Engine Outcome</th>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Human Review</th>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Criteria (Met / Missing / Unmet)</th>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Created</th>
                    <th style={{ padding: "0.6rem 0.5rem" }}>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {assessments.map((a) => (
                    <tr key={a.id} style={{ borderBottom: "1px solid #E2E8F0" }}>
                      <td style={{ padding: "0.6rem 0.5rem" }}>
                        v{a.assessment_version}
                        <div style={{ fontSize: "0.75rem", color: "#64748B" }}>
                          <code>{a.candidate_id.slice(0, 8)}...</code>
                        </div>
                      </td>
                      <td style={{ padding: "0.6rem 0.5rem" }}>
                        <span className="badge" style={statusBadgeStyle(a.overall_status)}>
                          {a.overall_status}
                        </span>
                      </td>
                      <td style={{ padding: "0.6rem 0.5rem" }}>
                        <span className="badge" style={statusBadgeStyle(a.human_review_status)}>
                          {a.human_review_status}
                        </span>
                        {a.reviewed_decision && (
                          <div style={{ fontSize: "0.75rem", color: "#475569", marginTop: 2 }}>
                            Decision: {a.reviewed_decision}
                          </div>
                        )}
                      </td>
                      <td style={{ padding: "0.6rem 0.5rem" }}>
                        {a.required_met_count} / {a.required_missing_count} / {a.required_unmet_count}
                      </td>
                      <td style={{ padding: "0.6rem 0.5rem", fontSize: "0.8rem", color: "#475569" }}>
                        {new Date(a.created_at).toLocaleString()}
                      </td>
                      <td style={{ padding: "0.6rem 0.5rem" }}>
                        <Link href={`/assessments/${a.id}`} className="btn btn-secondary">
                          {isStaff ? "Inspect & Review" : "View Details"}
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>
    </>
  );
}
