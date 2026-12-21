"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  EvidenceBlock,
  ResumeEvidenceResponse,
  ResumeExtraction,
  ResumeItem,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function ResumeReviewPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const resumeId = params.id;

  const [user, setUser] = useState<User | null>(null);
  const [resume, setResume] = useState<ResumeItem | null>(null);
  const [extractions, setExtractions] = useState<ResumeExtraction[]>([]);
  const [evidence, setEvidence] = useState<ResumeEvidenceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [extracting, setExtracting] = useState(false);
  const [buildingProfile, setBuildingProfile] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [editingBlockId, setEditingBlockId] = useState<string | null>(null);
  const [correctedText, setCorrectedText] = useState("");
  const [correctionReason, setCorrectionReason] = useState("");
  const [savingCorrection, setSavingCorrection] = useState(false);

  const loadData = useCallback(async () => {
    try {
      const [me, resMeta, extList, ev] = await Promise.all([
        apiFetch<User>("/auth/me"),
        apiFetch<ResumeItem>(`/resumes/${resumeId}`),
        apiFetch<ResumeExtraction[]>(`/resumes/${resumeId}/extractions`),
        apiFetch<ResumeEvidenceResponse>(`/resumes/${resumeId}/evidence`),
      ]);
      setUser(me);
      setResume(resMeta);
      setExtractions(extList);
      setEvidence(ev);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      } else {
        setError(err instanceof Error ? err.message : "Failed to load resume evidence.");
      }
    } finally {
      setLoading(false);
    }
  }, [resumeId, router]);

  useEffect(() => {
    let active = true;
    void Promise.resolve().then(() => {
      if (active) {
        return loadData();
      }
      return undefined;
    });
    return () => {
      active = false;
    };
  }, [loadData]);

  async function handleExtract(force = false) {
    setError(null);
    setStatusMsg(null);
    setExtracting(true);
    try {
      const res = await apiFetch<ResumeExtraction>(
        `/resumes/${resumeId}/extract?force=${force ? "true" : "false"}`,
        { method: "POST" }
      );
      if (res.status === "FAILED") {
        setError(
          `Extraction failed (${res.error_code || "EXTRACTION_ERROR"}).` +
            (res.error_code === "NO_EXTRACTABLE_TEXT"
              ? " Document appears to be scanned or image-only without selectable text."
              : "")
        );
      } else {
        setStatusMsg(
          `Extraction v${res.extraction_version} completed (${res.block_count} blocks).`
        );
      }
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Extraction request failed.");
    } finally {
      setExtracting(false);
    }
  }

  async function handleBuildProfile() {
    setError(null);
    setStatusMsg(null);
    setBuildingProfile(true);
    try {
      await apiFetch(`/resumes/${resumeId}/profile/extract`, { method: "POST" });
      router.push("/profile");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to build structured profile.");
    } finally {
      setBuildingProfile(false);
    }
  }

  function startCorrection(block: EvidenceBlock) {
    setEditingBlockId(block.id);
    setCorrectedText(block.latest_correction?.corrected_text || block.raw_text);
    setCorrectionReason(block.latest_correction?.reason || "");
    setError(null);
    setStatusMsg(null);
  }

  async function submitCorrection(e: FormEvent, blockId: string) {
    e.preventDefault();
    setSavingCorrection(true);
    setError(null);
    setStatusMsg(null);
    try {
      await apiFetch(`/resumes/${resumeId}/evidence/${blockId}/corrections`, {
        method: "POST",
        body: JSON.stringify({
          corrected_text: correctedText,
          reason: correctionReason || null,
        }),
      });
      setEditingBlockId(null);
      setStatusMsg("Correction saved. Original extracted text remains preserved.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save correction.");
    } finally {
      setSavingCorrection(false);
    }
  }

  if (loading) {
    return <main className="container">Loading resume evidence...</main>;
  }

  const latestExtraction = extractions[0] || null;
  const isCandidateOwner = user?.roles.includes("CANDIDATE") ?? false;

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div style={{ marginBottom: "0.75rem" }}>
          <Link href="/resumes" style={{ fontSize: "0.9rem" }}>
            &larr; Back to Resumes
          </Link>
        </div>

        {error && (
          <div className="error-box" role="alert">
            {error}
          </div>
        )}
        {statusMsg && (
          <div
            role="status"
            style={{
              background: "#DCFCE7",
              border: "1px solid #BBF7D0",
              color: "#15803D",
              padding: "0.75rem 1rem",
              borderRadius: 6,
              marginBottom: "1rem",
              fontSize: "0.9rem",
            }}
          >
            {statusMsg}
          </div>
        )}

        {resume && (
          <div className="card">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: "0.75rem",
              }}
            >
              <div>
                <h1 style={{ margin: "0 0 0.25rem 0" }}>{resume.original_filename}</h1>
                <p style={{ margin: 0, color: "#64748B", fontSize: "0.9rem" }}>
                  Format: {resume.detected_file_type.toUpperCase()} · Latest extraction:{" "}
                  <strong>
                    {latestExtraction
                      ? `v${latestExtraction.extraction_version} (${latestExtraction.status})`
                      : "Not started"}
                  </strong>
                  {latestExtraction?.error_code ? ` · ${latestExtraction.error_code}` : ""}
                  {latestExtraction?.extraction_method
                    ? ` · Method: ${latestExtraction.extraction_method}`
                    : ""}
                  {latestExtraction?.confidence !== undefined &&
                  latestExtraction?.confidence !== null
                    ? ` · Confidence: ${Math.round(latestExtraction.confidence * 100)}%`
                    : ""}
                </p>
                {latestExtraction?.quality_flags_json &&
                  latestExtraction.quality_flags_json.length > 0 && (
                    <p style={{ margin: "0.25rem 0 0 0", fontSize: "0.8rem", color: "#92400E" }}>
                      Flags: {latestExtraction.quality_flags_json.join(", ")}
                    </p>
                  )}
              </div>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button
                  type="button"
                  className="btn"
                  disabled={extracting}
                  onClick={() => handleExtract(false)}
                >
                  {extracting ? "Extracting..." : "Extract Text"}
                </button>
                {latestExtraction && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    disabled={extracting}
                    onClick={() => handleExtract(true)}
                  >
                    Re-extract
                  </button>
                )}
                {latestExtraction?.status === "COMPLETED" && isCandidateOwner && (
                  <button
                    type="button"
                    className="btn"
                    disabled={buildingProfile}
                    onClick={handleBuildProfile}
                  >
                    {buildingProfile ? "Building Profile..." : "Build Structured Profile"}
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Extracted Evidence</h2>
          {!evidence || evidence.blocks.length === 0 ? (
            <p style={{ color: "#64748B", margin: 0 }}>
              No extracted text blocks available yet. Click &ldquo;Extract Text&rdquo; to extract
              document content.
            </p>
          ) : (
            evidence.blocks.map((blk) => (
              <div
                key={blk.id}
                style={{
                  border: "1px solid #DCE5F1",
                  borderRadius: 6,
                  padding: "1rem",
                  marginBottom: "1rem",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    marginBottom: "0.5rem",
                  }}
                >
                  <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                    <span className="badge">
                      {blk.page_number !== null
                        ? `Page ${blk.page_number}`
                        : `${blk.block_type.toUpperCase()} #${blk.block_index + 1}`}
                    </span>
                    {blk.latest_correction && (
                      <span className="badge badge-published">Candidate Corrected</span>
                    )}
                  </div>
                  {isCandidateOwner && editingBlockId !== blk.id && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => startCorrection(blk)}
                    >
                      Correct Text
                    </button>
                  )}
                </div>

                <div style={{ marginBottom: blk.latest_correction ? "0.75rem" : 0 }}>
                  <div style={{ fontSize: "0.8rem", fontWeight: 600, color: "#64748B" }}>
                    Original Extracted Text (Immutable)
                  </div>
                  <pre
                    style={{
                      whiteSpace: "pre-wrap",
                      fontFamily: "inherit",
                      background: "#F7F9FC",
                      border: "1px solid #DCE5F1",
                      borderRadius: 6,
                      padding: "0.75rem",
                      margin: "0.25rem 0 0 0",
                      fontSize: "0.9rem",
                    }}
                  >
                    {blk.raw_text}
                  </pre>
                </div>

                {blk.latest_correction && (
                  <div>
                    <div style={{ fontSize: "0.8rem", fontWeight: 600, color: "#15803D" }}>
                      Candidate Correction (
                      {new Date(blk.latest_correction.created_at).toLocaleString()})
                    </div>
                    <pre
                      style={{
                        whiteSpace: "pre-wrap",
                        fontFamily: "inherit",
                        background: "#F0FDF4",
                        border: "1px solid #BBF7D0",
                        borderRadius: 6,
                        padding: "0.75rem",
                        margin: "0.25rem 0 0 0",
                        fontSize: "0.9rem",
                      }}
                    >
                      {blk.latest_correction.corrected_text}
                    </pre>
                  </div>
                )}

                {editingBlockId === blk.id && (
                  <form
                    onSubmit={(e) => submitCorrection(e, blk.id)}
                    style={{ marginTop: "0.75rem", borderTop: "1px solid #DCE5F1", paddingTop: "0.75rem" }}
                  >
                    <div className="field">
                      <label className="label" htmlFor={`corr-${blk.id}`}>
                        Corrected Text
                      </label>
                      <textarea
                        id={`corr-${blk.id}`}
                        className="textarea"
                        rows={4}
                        value={correctedText}
                        onChange={(e) => setCorrectedText(e.target.value)}
                        required
                      />
                    </div>
                    <div className="field">
                      <label className="label" htmlFor={`reason-${blk.id}`}>
                        Reason (Optional)
                      </label>
                      <input
                        id={`reason-${blk.id}`}
                        className="input"
                        value={correctionReason}
                        onChange={(e) => setCorrectionReason(e.target.value)}
                        placeholder="e.g., Fixed hyphenated line break"
                      />
                    </div>
                    <div style={{ display: "flex", gap: "0.5rem" }}>
                      <button type="submit" className="btn" disabled={savingCorrection}>
                        {savingCorrection ? "Saving..." : "Save Correction"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        disabled={savingCorrection}
                        onClick={() => setEditingBlockId(null)}
                      >
                        Cancel
                      </button>
                    </div>
                  </form>
                )}
              </div>
            ))
          )}
        </div>
      </main>
    </>
  );
}
