"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  CandidateProfileEntryItem,
  CandidateSkillItem,
  ProfileItemEvidence,
  ResumeItem,
  StructuredProfile,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

function statusBadgeStyle(status: string): React.CSSProperties {
  if (status === "CONFIRMED" || status === "CORRECTED") {
    return { background: "#DCFCE7", color: "#15803D", borderColor: "#BBF7D0" };
  }
  if (status === "UNCERTAIN") {
    return { background: "#FEF3C7", color: "#92400E", borderColor: "#FDE68A" };
  }
  return {};
}

export default function CandidateProfilePage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState<StructuredProfile | null>(null);
  const [resumes, setResumes] = useState<ResumeItem[]>([]);
  const [selectedResumeId, setSelectedResumeId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [extracting, setExtracting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [inspectedEvidence, setInspectedEvidence] = useState<ProfileItemEvidence | null>(null);

  // Skill edit state
  const [editingSkillId, setEditingSkillId] = useState<string | null>(null);
  const [skillNameInput, setSkillNameInput] = useState("");
  const [skillReasonInput, setSkillReasonInput] = useState("");

  // Entry edit state
  const [editingEntryId, setEditingEntryId] = useState<string | null>(null);
  const [entryTitle, setEntryTitle] = useState("");
  const [entryOrg, setEntryOrg] = useState("");
  const [entryStart, setEntryStart] = useState("");
  const [entryEnd, setEntryEnd] = useState("");
  const [entryDesc, setEntryDesc] = useState("");
  const [entryReason, setEntryReason] = useState("");

  const loadData = useCallback(async () => {
    try {
      const me = await apiFetch<User>("/auth/me");
      setUser(me);
      if (!me.roles.includes("CANDIDATE")) {
        setError("Structured profile editing is only available for candidate accounts.");
        return;
      }
      const [prof, resList] = await Promise.all([
        apiFetch<StructuredProfile>("/profiles/me"),
        apiFetch<ResumeItem[]>("/resumes"),
      ]);
      setProfile(prof);
      setResumes(resList);
      const active = resList.find((r) => r.is_active) || resList[0];
      if (active) {
        setSelectedResumeId((prev) => prev || active.id);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      } else {
        setError(err instanceof Error ? err.message : "Failed to load structured profile.");
      }
    } finally {
      setLoading(false);
    }
  }, [router]);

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

  async function handleExtractProfile(force = false) {
    if (!selectedResumeId) {
      setError("Upload and extract text from a resume first.");
      return;
    }
    setError(null);
    setStatusMsg(null);
    setExtracting(true);
    try {
      await apiFetch(`/resumes/${selectedResumeId}/extract`, { method: "POST" });
      const res = await apiFetch<{ profile_version: number; items_extracted: number }>(
        `/resumes/${selectedResumeId}/profile/extract?force=${force ? "true" : "false"}`,
        { method: "POST" }
      );
      setStatusMsg(
        `Profile v${res.profile_version} extracted (${res.items_extracted} evidence-linked items).`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Profile extraction failed.");
    } finally {
      setExtracting(false);
    }
  }

  async function inspectEvidence(targetType: "skill" | "entry", targetId: string) {
    setError(null);
    try {
      const ev = await apiFetch<ProfileItemEvidence>(
        `/profiles/items/${targetType}/${targetId}/evidence`
      );
      setInspectedEvidence(ev);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load evidence.");
    }
  }

  async function confirmSkill(skillId: string) {
    setError(null);
    setStatusMsg(null);
    try {
      await apiFetch(`/profiles/skills/${skillId}/correct`, {
        method: "POST",
        body: JSON.stringify({ action: "CONFIRMED" }),
      });
      setStatusMsg("Skill confirmed.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to confirm skill.");
    }
  }

  function startSkillEdit(sk: CandidateSkillItem) {
    setEditingSkillId(sk.id);
    setSkillNameInput(sk.normalized_name);
    setSkillReasonInput("");
  }

  async function submitSkillEdit(e: FormEvent, skillId: string) {
    e.preventDefault();
    setError(null);
    try {
      await apiFetch(`/profiles/skills/${skillId}/correct`, {
        method: "POST",
        body: JSON.stringify({
          action: "CORRECTED",
          normalized_name: skillNameInput,
          reason: skillReasonInput || null,
        }),
      });
      setEditingSkillId(null);
      setStatusMsg("Skill updated. Original wording and source evidence remain preserved.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update skill.");
    }
  }

  async function confirmEntry(entryId: string) {
    setError(null);
    setStatusMsg(null);
    try {
      await apiFetch(`/profiles/entries/${entryId}/correct`, {
        method: "POST",
        body: JSON.stringify({ action: "CONFIRMED" }),
      });
      setStatusMsg("Entry confirmed.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to confirm entry.");
    }
  }

  function startEntryEdit(ent: CandidateProfileEntryItem) {
    setEditingEntryId(ent.id);
    setEntryTitle(ent.title || "");
    setEntryOrg(ent.organization || "");
    setEntryStart(ent.start_date_text || "");
    setEntryEnd(ent.end_date_text || "");
    setEntryDesc(ent.description || "");
    setEntryReason("");
  }

  async function submitEntryEdit(e: FormEvent, entryId: string) {
    e.preventDefault();
    setError(null);
    try {
      await apiFetch(`/profiles/entries/${entryId}/correct`, {
        method: "POST",
        body: JSON.stringify({
          action: "CORRECTED",
          title: entryTitle,
          organization: entryOrg,
          start_date_text: entryStart,
          end_date_text: entryEnd,
          description: entryDesc,
          reason: entryReason || null,
        }),
      });
      setEditingEntryId(null);
      setStatusMsg("Entry updated. Original source snippet remains preserved.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update entry.");
    }
  }

  function renderEntrySection(heading: string, items: CandidateProfileEntryItem[]) {
    return (
      <div className="card">
        <h2 style={{ marginTop: 0 }}>{heading}</h2>
        {items.length === 0 ? (
          <p style={{ color: "#64748B", margin: 0 }}>No {heading.toLowerCase()} extracted yet.</p>
        ) : (
          items.map((ent) => (
            <div
              key={ent.id}
              style={{
                border: "1px solid #DCE5F1",
                borderRadius: 6,
                padding: "0.9rem",
                marginBottom: "0.75rem",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "flex-start",
                  flexWrap: "wrap",
                  gap: "0.5rem",
                }}
              >
                <div>
                  <strong>{ent.title || "Untitled"}</strong>
                  {ent.organization ? ` · ${ent.organization}` : ""}
                  <div style={{ fontSize: "0.85rem", color: "#64748B" }}>
                    {ent.start_date_text || ent.end_date_text
                      ? `${ent.start_date_text || "Unknown start"} – ${ent.end_date_text || "Unknown end"}`
                      : "Dates not stated"}
                  </div>
                  {ent.description && (
                    <p style={{ margin: "0.35rem 0 0 0", fontSize: "0.9rem" }}>{ent.description}</p>
                  )}
                </div>
                <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
                  <span className="badge" style={statusBadgeStyle(ent.review_status)}>
                    {ent.review_status}
                  </span>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => inspectEvidence("entry", ent.id)}
                  >
                    Evidence
                  </button>
                  {ent.review_status !== "CONFIRMED" && (
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => confirmEntry(ent.id)}
                    >
                      Confirm
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => startEntryEdit(ent)}
                  >
                    Correct
                  </button>
                </div>
              </div>

              {editingEntryId === ent.id && (
                <form
                  onSubmit={(e) => submitEntryEdit(e, ent.id)}
                  style={{ marginTop: "0.75rem", borderTop: "1px solid #DCE5F1", paddingTop: "0.75rem" }}
                >
                  <div className="field">
                    <label className="label" htmlFor={`et-${ent.id}`}>Title / Degree</label>
                    <input
                      id={`et-${ent.id}`}
                      className="input"
                      value={entryTitle}
                      onChange={(e) => setEntryTitle(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label className="label" htmlFor={`eo-${ent.id}`}>Organization / Institution</label>
                    <input
                      id={`eo-${ent.id}`}
                      className="input"
                      value={entryOrg}
                      onChange={(e) => setEntryOrg(e.target.value)}
                    />
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.5rem" }}>
                    <div className="field">
                      <label className="label" htmlFor={`es-${ent.id}`}>Start Date</label>
                      <input
                        id={`es-${ent.id}`}
                        className="input"
                        value={entryStart}
                        onChange={(e) => setEntryStart(e.target.value)}
                        placeholder="e.g. May 2021"
                      />
                    </div>
                    <div className="field">
                      <label className="label" htmlFor={`ee-${ent.id}`}>End Date</label>
                      <input
                        id={`ee-${ent.id}`}
                        className="input"
                        value={entryEnd}
                        onChange={(e) => setEntryEnd(e.target.value)}
                        placeholder="e.g. Present"
                      />
                    </div>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor={`ed-${ent.id}`}>Description</label>
                    <textarea
                      id={`ed-${ent.id}`}
                      className="textarea"
                      rows={2}
                      value={entryDesc}
                      onChange={(e) => setEntryDesc(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label className="label" htmlFor={`er-${ent.id}`}>Reason (Optional)</label>
                    <input
                      id={`er-${ent.id}`}
                      className="input"
                      value={entryReason}
                      onChange={(e) => setEntryReason(e.target.value)}
                    />
                  </div>
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    <button type="submit" className="btn">Save Correction</button>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setEditingEntryId(null)}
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
    );
  }

  if (loading) {
    return <main className="container">Loading structured profile...</main>;
  }

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Structured Candidate Profile</h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            Every structured field links directly to its source resume evidence. Machine-extracted
            fields remain distinct from candidate-confirmed and corrected values.
          </p>

          {error && <div className="error-box" role="alert">{error}</div>}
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

          {resumes.length === 0 ? (
            <p style={{ margin: 0 }}>
              No validated resumes found. <Link href="/resumes">Upload a resume</Link> to build your
              profile.
            </p>
          ) : (
            <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", alignItems: "center" }}>
              <select
                aria-label="Select resume for profile extraction"
                className="select"
                style={{ maxWidth: 320 }}
                value={selectedResumeId}
                onChange={(e) => setSelectedResumeId(e.target.value)}
              >
                {resumes.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.original_filename} {r.is_active ? "(Active)" : ""}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="btn"
                disabled={extracting}
                onClick={() => handleExtractProfile(false)}
              >
                {extracting ? "Extracting..." : "Extract Profile"}
              </button>
              {profile?.latest_extraction && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={extracting}
                  onClick={() => handleExtractProfile(true)}
                >
                  Refresh Profile
                </button>
              )}
            </div>
          )}

          {profile?.latest_extraction && (
            <p style={{ margin: "0.75rem 0 0 0", fontSize: "0.85rem", color: "#64748B" }}>
              Profile extraction v{profile.latest_extraction.profile_version} ·{" "}
              {profile.latest_extraction.items_extracted} items · Extractor:{" "}
              <code>{profile.latest_extraction.extractor_name}</code>
            </p>
          )}
        </div>

        {inspectedEvidence && (
          <div className="card" style={{ borderColor: "#2563EB" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 style={{ marginTop: 0 }}>Source Evidence Inspection</h2>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setInspectedEvidence(null)}
              >
                Close
              </button>
            </div>
            <p style={{ fontSize: "0.85rem", color: "#64748B" }}>
              Location:{" "}
              {inspectedEvidence.page_number !== null
                ? `Page ${inspectedEvidence.page_number}`
                : inspectedEvidence.block_type.toUpperCase()}
            </p>
            <div style={{ fontSize: "0.8rem", fontWeight: 600, color: "#64748B" }}>
              Supporting Snippet
            </div>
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
              {inspectedEvidence.source_snippet}
            </pre>
            {inspectedEvidence.correction_history.length > 0 && (
              <div style={{ marginTop: "0.75rem" }}>
                <strong style={{ fontSize: "0.85rem" }}>Correction History</strong>
                <ul style={{ fontSize: "0.85rem", color: "#64748B" }}>
                  {inspectedEvidence.correction_history.map((c) => (
                    <li key={c.id}>
                      {c.action} at {new Date(c.created_at).toLocaleString()}
                      {c.reason ? ` — ${c.reason}` : ""}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Skills</h2>
          {!profile || profile.skills.length === 0 ? (
            <p style={{ color: "#64748B", margin: 0 }}>No skills extracted yet.</p>
          ) : (
            profile.skills.map((sk) => (
              <div
                key={sk.id}
                style={{
                  border: "1px solid #DCE5F1",
                  borderRadius: 6,
                  padding: "0.75rem",
                  marginBottom: "0.5rem",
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
                    <strong>{sk.normalized_name}</strong>{" "}
                    <span style={{ fontSize: "0.85rem", color: "#64748B" }}>
                      (Original: &ldquo;{sk.original_text}&rdquo; · {sk.evidence_type})
                    </span>
                  </div>
                  <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                    <span className="badge" style={statusBadgeStyle(sk.review_status)}>
                      {sk.review_status}
                    </span>
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => inspectEvidence("skill", sk.id)}
                    >
                      Evidence
                    </button>
                    {sk.review_status !== "CONFIRMED" && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => confirmSkill(sk.id)}
                      >
                        Confirm
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => startSkillEdit(sk)}
                    >
                      Correct
                    </button>
                  </div>
                </div>
                {editingSkillId === sk.id && (
                  <form
                    onSubmit={(e) => submitSkillEdit(e, sk.id)}
                    style={{ marginTop: "0.75rem", borderTop: "1px solid #DCE5F1", paddingTop: "0.75rem" }}
                  >
                    <div className="field">
                      <label className="label" htmlFor={`sk-${sk.id}`}>Normalized Skill Name</label>
                      <input
                        id={`sk-${sk.id}`}
                        className="input"
                        value={skillNameInput}
                        onChange={(e) => setSkillNameInput(e.target.value)}
                        required
                      />
                    </div>
                    <div className="field">
                      <label className="label" htmlFor={`skr-${sk.id}`}>Reason (Optional)</label>
                      <input
                        id={`skr-${sk.id}`}
                        className="input"
                        value={skillReasonInput}
                        onChange={(e) => setSkillReasonInput(e.target.value)}
                      />
                    </div>
                    <div style={{ display: "flex", gap: "0.5rem" }}>
                      <button type="submit" className="btn">Save Correction</button>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => setEditingSkillId(null)}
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

        {renderEntrySection("Work Experience", profile?.experience || [])}
        {renderEntrySection("Education", profile?.education || [])}
        {renderEntrySection("Projects", profile?.projects || [])}
        {renderEntrySection("Certifications", profile?.certifications || [])}
      </main>
    </>
  );
}
