"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { NavBar } from "@/components/NavBar";
import {
  API_BASE,
  ApiError,
  Job,
  User,
  VoiceConsent,
  VoiceQuestion,
  VoiceResponseItem,
  apiFetch,
  assessVoiceResponse,
  correctVoiceTranscript,
  createVoiceQuestion,
  deleteVoiceResponse,
  getVoiceConsent,
  grantVoiceConsent,
  listVoiceQuestions,
  listVoiceResponses,
  reviewVoiceAssessment,
  revokeVoiceConsent,
  uploadVoiceResponse,
} from "@/lib/api";

export default function VoiceAssessmentPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedJobVersionId, setSelectedJobVersionId] = useState("");
  const [consent, setConsent] = useState<VoiceConsent | null>(null);
  const [questions, setQuestions] = useState<VoiceQuestion[]>([]);
  const [responses, setResponses] = useState<VoiceResponseItem[]>([]);
  const [selectedQuestionId, setSelectedQuestionId] = useState("");
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [transcriptHint, setTranscriptHint] = useState("");
  const [correctionDrafts, setCorrectionDrafts] = useState<Record<string, string>>({});
  const [reviewRationales, setReviewRationales] = useState<Record<string, string>>({});
  const [newPrompt, setNewPrompt] = useState("");
  const [newCriterion, setNewCriterion] = useState("Technical Accuracy");
  const [newKeywords, setNewKeywords] = useState("alembic, migration, rollback");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const isCandidate = Boolean(user?.roles.includes("CANDIDATE"));
  const isStaff = Boolean(
    user?.roles.some((r) => ["RECRUITER", "REVIEWER", "ADMIN"].includes(r))
  );

  const loadJobContext = useCallback(
    async (jvId: string, candidateMode: boolean) => {
      if (!jvId) return;
      const [qs, resps] = await Promise.all([
        listVoiceQuestions(jvId),
        listVoiceResponses(jvId),
      ]);
      setQuestions(qs);
      if (qs.length > 0) {
        setSelectedQuestionId((prev) => prev || qs[0].id);
      } else {
        setSelectedQuestionId("");
      }
      setResponses(resps);
      if (candidateMode) {
        const c = await getVoiceConsent(jvId);
        setConsent(c);
      }
    },
    []
  );

  useEffect(() => {
    let active = true;
    async function init() {
      try {
        const me = await apiFetch<User>("/auth/me");
        if (!active) return;
        setUser(me);
        const allJobs = await apiFetch<Job[]>("/jobs");
        if (!active) return;
        const published = allJobs.filter((j) => j.published_version !== null);
        setJobs(published);
        const firstJv = published[0]?.published_version?.id || "";
        setSelectedJobVersionId(firstJv);
        if (firstJv) {
          await loadJobContext(firstJv, me.roles.includes("CANDIDATE"));
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.push("/login");
          return;
        }
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load voice assessments.");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void init();
    return () => {
      active = false;
    };
  }, [router, loadJobContext]);

  async function handleJobChange(jvId: string) {
    setSelectedJobVersionId(jvId);
    setError(null);
    setNotice(null);
    try {
      await loadJobContext(jvId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load job voice data.");
    }
  }

  async function handleGrantConsent() {
    if (!selectedJobVersionId) return;
    setBusy(true);
    setError(null);
    try {
      const c = await grantVoiceConsent(selectedJobVersionId);
      setConsent(c);
      setNotice("Explicit voice assessment consent recorded.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to grant consent.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRevokeConsent() {
    if (!selectedJobVersionId) return;
    setBusy(true);
    setError(null);
    try {
      await revokeVoiceConsent(selectedJobVersionId);
      setConsent(null);
      setNotice("Voice consent revoked and private audio deleted.");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to revoke consent.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateQuestion(e: FormEvent) {
    e.preventDefault();
    if (!selectedJobVersionId) return;
    setBusy(true);
    setError(null);
    try {
      const kws = newKeywords
        .split(",")
        .map((k) => k.trim())
        .filter(Boolean);
      await createVoiceQuestion({
        job_version_id: selectedJobVersionId,
        question_order: questions.length + 1,
        prompt_text: newPrompt,
        rubric_criteria: [
          {
            criterion: newCriterion,
            description: "Job-related technical rubric criterion.",
            expected_keywords: kws.length > 0 ? kws : ["experience"],
            max_points: 5,
          },
        ],
        max_duration_seconds: 180,
      });
      setNewPrompt("");
      setNotice("Standardized interview question created.");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create question.");
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadAudio(e: FormEvent) {
    e.preventDefault();
    if (!selectedJobVersionId || !selectedQuestionId || !audioFile) return;
    setBusy(true);
    setError(null);
    try {
      await uploadVoiceResponse(
        selectedJobVersionId,
        selectedQuestionId,
        audioFile,
        transcriptHint
      );
      setAudioFile(null);
      setTranscriptHint("");
      setNotice("Audio uploaded to private storage.");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to upload audio.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCorrectTranscript(responseId: string) {
    const text = correctionDrafts[responseId]?.trim();
    if (!text) return;
    setBusy(true);
    setError(null);
    try {
      await correctVoiceTranscript(responseId, text);
      setNotice("Transcript correction saved (original preserved).");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save transcript correction.");
    } finally {
      setBusy(false);
    }
  }

  async function handleAssess(responseId: string) {
    setBusy(true);
    setError(null);
    try {
      await assessVoiceResponse(responseId);
      setNotice("Content-only rubric assessment generated (pending human review).");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to evaluate rubric.");
    } finally {
      setBusy(false);
    }
  }

  async function handleReview(responseId: string, action: "APPROVE" | "OVERRIDE") {
    const rationale = reviewRationales[responseId]?.trim() || "";
    if (rationale.length < 10) {
      setError("Please enter a review rationale of at least 10 characters.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await reviewVoiceAssessment(responseId, {
        action,
        review_rationale: rationale,
        override_total_score: action === "OVERRIDE" ? 0 : undefined,
      });
      setNotice(`Voice rubric assessment ${action.toLowerCase()}d.`);
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit review.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteResponse(responseId: string) {
    setBusy(true);
    setError(null);
    try {
      await deleteVoiceResponse(responseId);
      setNotice("Private audio response deleted.");
      await loadJobContext(selectedJobVersionId, isCandidate);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete audio response.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ minHeight: "100vh", background: "#0B1220", color: "#F7F9FC" }}>
      <NavBar user={user} />
      <main style={{ maxWidth: 960, margin: "0 auto", padding: "1.5rem 1rem" }}>
        <h1 style={{ fontSize: "1.5rem", fontWeight: 700, marginBottom: "0.5rem" }}>
          Consent-Gated Voice Assessment
        </h1>
        <p style={{ color: "#94A3B8", fontSize: "0.9rem", marginBottom: "1.25rem" }}>
          Audio is stored privately with explicit consent and access auditing. Rubrics evaluate
          job-related answer content only — never emotion, accent, or personality.
        </p>

        {error && (
          <div
            role="alert"
            style={{
              background: "#3B1219",
              border: "1px solid #991B1B",
              color: "#FECACA",
              padding: "0.75rem 1rem",
              borderRadius: 6,
              marginBottom: "1rem",
            }}
          >
            {error}
          </div>
        )}
        {notice && (
          <div
            style={{
              background: "#0F2942",
              border: "1px solid #2563EB",
              color: "#DBEAFE",
              padding: "0.75rem 1rem",
              borderRadius: 6,
              marginBottom: "1rem",
            }}
          >
            {notice}
          </div>
        )}

        {loading ? (
          <p style={{ color: "#94A3B8" }}>Loading voice assessment workspace...</p>
        ) : jobs.length === 0 ? (
          <div
            style={{
              background: "#111C2C",
              border: "1px solid #1B2A41",
              padding: "1.25rem",
              borderRadius: 8,
            }}
          >
            No published job versions are available yet.
          </div>
        ) : (
          <div style={{ display: "grid", gap: "1.25rem" }}>
            <section
              style={{
                background: "#111C2C",
                border: "1px solid #1B2A41",
                padding: "1rem",
                borderRadius: 8,
              }}
            >
              <label style={{ display: "block", fontSize: "0.85rem", color: "#CBD5E1", marginBottom: 6 }}>
                Published Job Version
              </label>
              <select
                value={selectedJobVersionId}
                onChange={(e) => void handleJobChange(e.target.value)}
                style={{
                  width: "100%",
                  padding: "0.5rem",
                  background: "#0B1220",
                  color: "#F8FAFC",
                  border: "1px solid #334155",
                  borderRadius: 6,
                }}
              >
                {jobs.map((j) => (
                  <option key={j.id} value={j.published_version?.id}>
                    {j.published_version?.title} (v{j.published_version?.version_number})
                  </option>
                ))}
              </select>
            </section>

            {isCandidate && (
              <section
                style={{
                  background: "#111C2C",
                  border: "1px solid #1B2A41",
                  padding: "1rem",
                  borderRadius: 8,
                }}
              >
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                  1. Explicit Recording Consent
                </h2>
                {consent && consent.granted && !consent.revoked_at ? (
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "1rem", flexWrap: "wrap" }}>
                    <span style={{ color: "#86EFAC", fontSize: "0.9rem" }}>
                      Consent active (v{consent.consent_version}) — granted{" "}
                      {consent.granted_at ? new Date(consent.granted_at).toLocaleString() : ""}
                    </span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleRevokeConsent()}
                      style={{
                        padding: "0.45rem 0.9rem",
                        background: "#7F1D1D",
                        color: "#FEE2E2",
                        border: "1px solid #991B1B",
                        borderRadius: 6,
                        cursor: "pointer",
                      }}
                    >
                      Revoke Consent & Delete Audio
                    </button>
                  </div>
                ) : (
                  <div>
                    <p style={{ fontSize: "0.85rem", color: "#CBD5E1", marginBottom: "0.75rem" }}>
                      Consent is required before uploading audio. Declining will never
                      automatically reject your application.
                    </p>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleGrantConsent()}
                      style={{
                        padding: "0.5rem 1rem",
                        background: "#2563EB",
                        color: "#FFFFFF",
                        border: "none",
                        borderRadius: 6,
                        cursor: "pointer",
                      }}
                    >
                      Grant Explicit Voice Consent
                    </button>
                  </div>
                )}
              </section>
            )}

            {isStaff && (
              <section
                style={{
                  background: "#111C2C",
                  border: "1px solid #1B2A41",
                  padding: "1rem",
                  borderRadius: 8,
                }}
              >
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                  Create Standardized Interview Question
                </h2>
                <form onSubmit={handleCreateQuestion} style={{ display: "grid", gap: "0.65rem" }}>
                  <textarea
                    required
                    minLength={10}
                    placeholder="Interview question prompt..."
                    value={newPrompt}
                    onChange={(e) => setNewPrompt(e.target.value)}
                    rows={2}
                    style={{
                      padding: "0.5rem",
                      background: "#0B1220",
                      color: "#F8FAFC",
                      border: "1px solid #334155",
                      borderRadius: 6,
                    }}
                  />
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem" }}>
                    <input
                      required
                      placeholder="Rubric criterion name"
                      value={newCriterion}
                      onChange={(e) => setNewCriterion(e.target.value)}
                      style={{
                        padding: "0.5rem",
                        background: "#0B1220",
                        color: "#F8FAFC",
                        border: "1px solid #334155",
                        borderRadius: 6,
                      }}
                    />
                    <input
                      required
                      placeholder="Expected keywords (comma-separated)"
                      value={newKeywords}
                      onChange={(e) => setNewKeywords(e.target.value)}
                      style={{
                        padding: "0.5rem",
                        background: "#0B1220",
                        color: "#F8FAFC",
                        border: "1px solid #334155",
                        borderRadius: 6,
                      }}
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={busy}
                    style={{
                      width: "fit-content",
                      padding: "0.45rem 0.9rem",
                      background: "#2563EB",
                      color: "#FFFFFF",
                      border: "none",
                      borderRadius: 6,
                      cursor: "pointer",
                    }}
                  >
                    Add Standardized Question
                  </button>
                </form>
              </section>
            )}

            {isCandidate && questions.length > 0 && (
              <section
                style={{
                  background: "#111C2C",
                  border: "1px solid #1B2A41",
                  padding: "1rem",
                  borderRadius: 8,
                }}
              >
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                  2. Submit Voice Answer
                </h2>
                <form onSubmit={handleUploadAudio} style={{ display: "grid", gap: "0.65rem" }}>
                  <select
                    value={selectedQuestionId}
                    onChange={(e) => setSelectedQuestionId(e.target.value)}
                    style={{
                      padding: "0.5rem",
                      background: "#0B1220",
                      color: "#F8FAFC",
                      border: "1px solid #334155",
                      borderRadius: 6,
                    }}
                  >
                    {questions.map((q) => (
                      <option key={q.id} value={q.id}>
                        Q{q.question_order}: {q.prompt_text}
                      </option>
                    ))}
                  </select>
                  <input
                    type="file"
                    accept=".wav,.webm,.ogg,.mp3,.m4a,audio/*"
                    onChange={(e) => setAudioFile(e.target.files?.[0] || null)}
                  />
                  <textarea
                    placeholder="Optional transcript text (when local Whisper model is not configured)"
                    value={transcriptHint}
                    onChange={(e) => setTranscriptHint(e.target.value)}
                    rows={2}
                    style={{
                      padding: "0.5rem",
                      background: "#0B1220",
                      color: "#F8FAFC",
                      border: "1px solid #334155",
                      borderRadius: 6,
                    }}
                  />
                  <button
                    type="submit"
                    disabled={busy || !audioFile}
                    style={{
                      width: "fit-content",
                      padding: "0.45rem 0.9rem",
                      background: "#2563EB",
                      color: "#FFFFFF",
                      border: "none",
                      borderRadius: 6,
                      cursor: "pointer",
                    }}
                  >
                    Upload Private Audio Response
                  </button>
                </form>
              </section>
            )}

            <section
              style={{
                background: "#111C2C",
                border: "1px solid #1B2A41",
                padding: "1rem",
                borderRadius: 8,
              }}
            >
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.75rem" }}>
                Voice Responses & Content Rubric Review ({responses.length})
              </h2>
              {responses.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.9rem" }}>No voice responses recorded yet.</p>
              ) : (
                <div style={{ display: "grid", gap: "1rem" }}>
                  {responses.map((resp) => (
                    <div
                      key={resp.id}
                      style={{
                        background: "#0B1220",
                        border: "1px solid #1E293B",
                        padding: "0.9rem",
                        borderRadius: 6,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.5rem" }}>
                        <span style={{ fontWeight: 600, fontSize: "0.9rem" }}>
                          {resp.original_filename} ({resp.detected_format.toUpperCase()} • {resp.status})
                        </span>
                        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                          <a
                            href={`${API_BASE}/voice/responses/${resp.id}/audio`}
                            target="_blank"
                            rel="noreferrer"
                            style={{ color: "#60A5FA", fontSize: "0.85rem" }}
                          >
                            Stream Private Audio (Audited)
                          </a>
                          {isCandidate && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleDeleteResponse(resp.id)}
                              style={{
                                padding: "0.25rem 0.6rem",
                                background: "#7F1D1D",
                                color: "#FEE2E2",
                                border: "none",
                                borderRadius: 4,
                                fontSize: "0.8rem",
                                cursor: "pointer",
                              }}
                            >
                              Delete
                            </button>
                          )}
                        </div>
                      </div>

                      {resp.transcript && (
                        <div style={{ marginTop: "0.5rem", padding: "0.6rem", background: "#111C2C", borderRadius: 6 }}>
                          <div style={{ fontSize: "0.8rem", color: "#94A3B8" }}>
                            Original Transcript ({resp.transcript.stt_provider} v{resp.transcript.stt_model_version}):
                          </div>
                          <p style={{ fontSize: "0.9rem", margin: "0.25rem 0" }}>
                            {resp.transcript.original_text}
                          </p>
                          {resp.transcript.corrected_text && (
                            <div style={{ marginTop: "0.35rem", fontSize: "0.85rem", color: "#86EFAC" }}>
                              Candidate Correction: {resp.transcript.corrected_text}
                            </div>
                          )}
                          {isCandidate && (
                            <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem" }}>
                              <input
                                placeholder="Correct transcript wording..."
                                value={correctionDrafts[resp.id] ?? ""}
                                onChange={(e) =>
                                  setCorrectionDrafts((prev) => ({ ...prev, [resp.id]: e.target.value }))
                                }
                                style={{
                                  flex: 1,
                                  padding: "0.35rem 0.5rem",
                                  background: "#0B1220",
                                  color: "#F8FAFC",
                                  border: "1px solid #334155",
                                  borderRadius: 4,
                                }}
                              />
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleCorrectTranscript(resp.id)}
                                style={{
                                  padding: "0.35rem 0.7rem",
                                  background: "#1E293B",
                                  color: "#F8FAFC",
                                  border: "1px solid #334155",
                                  borderRadius: 4,
                                  cursor: "pointer",
                                }}
                              >
                                Save Correction
                              </button>
                            </div>
                          )}
                          {!resp.rubric_assessment && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleAssess(resp.id)}
                              style={{
                                marginTop: "0.5rem",
                                padding: "0.35rem 0.75rem",
                                background: "#2563EB",
                                color: "#FFFFFF",
                                border: "none",
                                borderRadius: 4,
                                cursor: "pointer",
                              }}
                            >
                              Run Content-Only Rubric Assessment
                            </button>
                          )}
                        </div>
                      )}

                      {resp.rubric_assessment && (
                        <div style={{ marginTop: "0.6rem", padding: "0.6rem", background: "#111C2C", borderRadius: 6 }}>
                          <div style={{ fontSize: "0.85rem", fontWeight: 600 }}>
                            Rubric Score: {resp.rubric_assessment.total_score} /{" "}
                            {resp.rubric_assessment.max_total_score} ({resp.rubric_assessment.review_status})
                          </div>
                          <div style={{ fontSize: "0.75rem", color: "#94A3B8", marginBottom: "0.4rem" }}>
                            {resp.rubric_assessment.advisory_notice}
                          </div>
                          {resp.rubric_assessment.criterion_scores.map((cs, i) => (
                            <div key={i} style={{ fontSize: "0.83rem", marginBottom: "0.25rem" }}>
                              <strong>{cs.criterion}</strong>: {cs.score}/{cs.max_points}
                              {cs.evidence_quote && (
                                <span style={{ color: "#CBD5E1" }}>
                                  {" "}
                                  — &ldquo;{cs.evidence_quote}&rdquo; ({cs.start_sec}s–{cs.end_sec}s)
                                </span>
                              )}
                            </div>
                          ))}
                          {isStaff && (
                            <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem", flexWrap: "wrap" }}>
                              <input
                                placeholder="Review rationale (min 10 chars)..."
                                value={reviewRationales[resp.id] ?? ""}
                                onChange={(e) =>
                                  setReviewRationales((prev) => ({ ...prev, [resp.id]: e.target.value }))
                                }
                                style={{
                                  flex: 1,
                                  minWidth: 200,
                                  padding: "0.35rem 0.5rem",
                                  background: "#0B1220",
                                  color: "#F8FAFC",
                                  border: "1px solid #334155",
                                  borderRadius: 4,
                                }}
                              />
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleReview(resp.id, "APPROVE")}
                                style={{
                                  padding: "0.35rem 0.7rem",
                                  background: "#166534",
                                  color: "#DCFCE7",
                                  border: "none",
                                  borderRadius: 4,
                                  cursor: "pointer",
                                }}
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleReview(resp.id, "OVERRIDE")}
                                style={{
                                  padding: "0.35rem 0.7rem",
                                  background: "#92400E",
                                  color: "#FEF3C7",
                                  border: "none",
                                  borderRadius: 4,
                                  cursor: "pointer",
                                }}
                              >
                                Override
                              </button>
                            </div>
                          )}
                        </div>
                      )}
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
