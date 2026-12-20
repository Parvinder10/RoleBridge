"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  CandidateSearchResponse,
  ProfileItemEvidence,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

const PAGE_SIZE = 10;

export default function CandidateSearchPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loadingAuth, setLoadingAuth] = useState(true);

  const [queryText, setQueryText] = useState("");
  const [mode, setMode] = useState<"hybrid" | "lexical" | "semantic" | "reranked">("hybrid");
  const [requiredSkillsRaw, setRequiredSkillsRaw] = useState("");
  const [preferredSkillsRaw, setPreferredSkillsRaw] = useState("");
  const [educationKeyword, setEducationKeyword] = useState("");
  const [certificationKeyword, setCertificationKeyword] = useState("");

  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [response, setResponse] = useState<CandidateSearchResponse | null>(null);
  const [offset, setOffset] = useState(0);

  const [inspectedEvidence, setInspectedEvidence] = useState<ProfileItemEvidence | null>(null);

  useEffect(() => {
    apiFetch<User>("/auth/me")
      .then((me) => {
        setUser(me);
        const allowed =
          me.roles.includes("RECRUITER") ||
          me.roles.includes("REVIEWER") ||
          me.roles.includes("ADMIN");
        if (!allowed) {
          setError("Candidate search is restricted to recruiters, reviewers, and administrators.");
        }
      })
      .catch(() => router.replace("/login"))
      .finally(() => setLoadingAuth(false));
  }, [router]);

  async function executeSearch(newOffset: number) {
    setError(null);
    setSearching(true);
    setInspectedEvidence(null);
    try {
      const reqSkills = requiredSkillsRaw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const prefSkills = preferredSkillsRaw
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      const res = await apiFetch<CandidateSearchResponse>("/search/candidates", {
        method: "POST",
        body: JSON.stringify({
          query_text: queryText,
          mode,
          required_skills: reqSkills,
          preferred_skills: prefSkills,
          education_keyword: educationKeyword.trim() || null,
          certification_keyword: certificationKeyword.trim() || null,
          limit: PAGE_SIZE,
          offset: newOffset,
        }),
      });
      setOffset(newOffset);
      setResponse(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Search request failed.");
    } finally {
      setSearching(false);
    }
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    executeSearch(0);
  }

  async function handleInspect(targetType: "skill" | "entry", targetId: string) {
    setError(null);
    try {
      const ev = await apiFetch<ProfileItemEvidence>(
        `/profiles/items/${targetType}/${targetId}/evidence`
      );
      setInspectedEvidence(ev);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load supporting evidence.");
    }
  }

  if (loadingAuth) {
    return <main className="container">Loading...</main>;
  }

  const isAuthorized =
    user &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Candidate Search</h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            Search structured candidate profiles using hybrid lexical + semantic retrieval. Search
            relevance is advisory only and is not a hiring eligibility decision.
          </p>

          {error && (
            <div className="error-box" role="alert">
              {error}
            </div>
          )}

          {isAuthorized && (
            <form onSubmit={onSubmit}>
              <div className="field">
                <label className="label" htmlFor="searchQuery">
                  Role Description or Natural-Language Query
                </label>
                <input
                  id="searchQuery"
                  className="input"
                  value={queryText}
                  onChange={(e) => setQueryText(e.target.value)}
                  placeholder="e.g., Find Python backend developers with PostgreSQL and FastAPI, preferably Docker"
                />
              </div>

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
                  gap: "0.75rem",
                }}
              >
                <div className="field">
                  <label className="label" htmlFor="searchMode">
                    Retrieval Mode
                  </label>
                  <select
                    id="searchMode"
                    className="select"
                    value={mode}
                    onChange={(e) =>
                      setMode(e.target.value as "hybrid" | "lexical" | "semantic" | "reranked")
                    }
                  >
                    <option value="hybrid">Hybrid (RRF)</option>
                    <option value="reranked">Calibrated Reranked (Evidence + Provenance)</option>
                    <option value="lexical">Lexical (PostgreSQL FTS)</option>
                    <option value="semantic">Semantic (pgvector)</option>
                  </select>
                </div>

                <div className="field">
                  <label className="label" htmlFor="reqSkills">
                    Required Skills (comma-separated)
                  </label>
                  <input
                    id="reqSkills"
                    className="input"
                    value={requiredSkillsRaw}
                    onChange={(e) => setRequiredSkillsRaw(e.target.value)}
                    placeholder="Python, PostgreSQL"
                  />
                </div>

                <div className="field">
                  <label className="label" htmlFor="prefSkills">
                    Preferred Skills (comma-separated)
                  </label>
                  <input
                    id="prefSkills"
                    className="input"
                    value={preferredSkillsRaw}
                    onChange={(e) => setPreferredSkillsRaw(e.target.value)}
                    placeholder="Docker, Kubernetes"
                  />
                </div>

                <div className="field">
                  <label className="label" htmlFor="eduFilter">
                    Education Keyword
                  </label>
                  <input
                    id="eduFilter"
                    className="input"
                    value={educationKeyword}
                    onChange={(e) => setEducationKeyword(e.target.value)}
                    placeholder="Computer Science"
                  />
                </div>

                <div className="field">
                  <label className="label" htmlFor="certFilter">
                    Certification Keyword
                  </label>
                  <input
                    id="certFilter"
                    className="input"
                    value={certificationKeyword}
                    onChange={(e) => setCertificationKeyword(e.target.value)}
                    placeholder="AWS"
                  />
                </div>
              </div>

              <button type="submit" className="btn" disabled={searching}>
                {searching ? "Searching..." : "Search Candidates"}
              </button>
            </form>
          )}
        </div>

        {response && !response.semantic_available && (
          <div
            role="status"
            style={{
              background: "#FEF3C7",
              border: "1px solid #FDE68A",
              color: "#92400E",
              padding: "0.75rem 1rem",
              borderRadius: 6,
              marginBottom: "1rem",
              fontSize: "0.9rem",
            }}
          >
            Semantic retrieval is currently unavailable ({response.semantic_status}). Results shown
            use lexical matching and structured filters only.
          </div>
        )}

        {inspectedEvidence && (
          <div className="card" style={{ borderColor: "#2563EB" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <h2 style={{ marginTop: 0 }}>Supporting Resume Evidence</h2>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setInspectedEvidence(null)}
              >
                Close
              </button>
            </div>
            <p style={{ fontSize: "0.85rem", color: "#64748B" }}>
              Source:{" "}
              {inspectedEvidence.page_number !== null
                ? `Page ${inspectedEvidence.page_number}`
                : inspectedEvidence.block_type.toUpperCase()}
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
              {inspectedEvidence.source_snippet}
            </pre>
            {inspectedEvidence.correction_history.length > 0 && (
              <div style={{ fontSize: "0.85rem", color: "#15803D", marginTop: "0.5rem" }}>
                Candidate corrections recorded: {inspectedEvidence.correction_history.length}
              </div>
            )}
          </div>
        )}

        {response && (
          <div className="card">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: "1rem",
              }}
            >
              <h2 style={{ margin: 0 }}>
                Results ({response.total_count}) · {response.latency_ms} ms
              </h2>
              <span className="badge">Mode: {response.mode}</span>
            </div>

            {response.results.length === 0 ? (
              <p style={{ color: "#64748B", margin: 0 }}>
                No matching candidate profiles found for the current query and filters.
              </p>
            ) : (
              response.results.map((r) => (
                <div
                  key={r.candidate_id}
                  style={{
                    border: "1px solid #DCE5F1",
                    borderRadius: 6,
                    padding: "1rem",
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
                      <strong>
                        #{r.rank} · {r.full_name}
                      </strong>
                      <div style={{ fontSize: "0.8rem", color: "#64748B" }}>
                        Candidate ID: <code>{r.candidate_id}</code>
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
                      {r.final_score !== undefined && (
                        <span className="badge">Score: {r.final_score.toFixed(4)}</span>
                      )}
                      <span className="badge">RRF: {r.rrf_score.toFixed(4)}</span>
                      <Link
                        href={`/assessments?candidate_id=${r.candidate_id}`}
                        className="btn btn-secondary"
                        style={{ padding: "0.2rem 0.55rem", fontSize: "0.8rem" }}
                      >
                        Evaluate Eligibility
                      </Link>
                      {r.lexical_rank !== null && (
                        <span className="badge">
                          Lexical #{r.lexical_rank} ({r.lexical_score})
                        </span>
                      )}
                      {r.semantic_rank !== null && (
                        <span className="badge">
                          Semantic #{r.semantic_rank} ({r.semantic_score})
                        </span>
                      )}
                    </div>
                  </div>

                  <p style={{ margin: "0.5rem 0", fontSize: "0.9rem" }}>{r.explanation_text}</p>

                  {r.provenance_summary && Object.keys(r.provenance_summary).length > 0 && (
                    <div style={{ marginBottom: "0.4rem", fontSize: "0.8rem", color: "#475569" }}>
                      <strong>Evidence Provenance:</strong>{" "}
                      {Object.entries(r.provenance_summary).map(([k, count]) => (
                        <span key={k} className="badge" style={{ marginRight: "0.3rem" }}>
                          {k}: {count}
                        </span>
                      ))}
                    </div>
                  )}

                  {r.missing_required_skills && r.missing_required_skills.length > 0 && (
                    <div style={{ marginBottom: "0.4rem", fontSize: "0.82rem", color: "#92400E" }}>
                      <strong>Missing Required Skills:</strong>{" "}
                      {r.missing_required_skills.join(", ")}
                    </div>
                  )}

                  {r.related_skill_hints && r.related_skill_hints.length > 0 && (
                    <div style={{ marginBottom: "0.4rem", fontSize: "0.82rem", color: "#475569" }}>
                      <strong>Related Skill Hints (Advisory / Inferred):</strong>{" "}
                      {r.related_skill_hints
                        .map(
                          (h) => `${h.related_candidate_skill} -> ${h.required_skill}`
                        )
                        .join("; ")}
                    </div>
                  )}

                  {r.matched_required_skills.length > 0 && (
                    <div style={{ marginBottom: "0.4rem", fontSize: "0.85rem" }}>
                      <strong>Required Skills:</strong>{" "}
                      {r.matched_required_skills.map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          className="badge"
                          style={{ marginRight: "0.35rem", cursor: "pointer" }}
                          onClick={() => handleInspect("skill", s.id)}
                          title="Inspect supporting evidence"
                        >
                          {s.normalized_name} ({s.review_status})
                        </button>
                      ))}
                    </div>
                  )}

                  {r.matched_preferred_skills.length > 0 && (
                    <div style={{ marginBottom: "0.4rem", fontSize: "0.85rem" }}>
                      <strong>Preferred Skills:</strong>{" "}
                      {r.matched_preferred_skills.map((s) => (
                        <button
                          key={s.id}
                          type="button"
                          className="badge"
                          style={{ marginRight: "0.35rem", cursor: "pointer" }}
                          onClick={() => handleInspect("skill", s.id)}
                          title="Inspect supporting evidence"
                        >
                          {s.normalized_name} ({s.review_status})
                        </button>
                      ))}
                    </div>
                  )}

                  {r.relevant_entries.length > 0 && (
                    <div style={{ fontSize: "0.85rem", color: "#475569" }}>
                      <strong>Profile Entries:</strong>
                      <ul style={{ margin: "0.25rem 0 0 1.25rem", padding: 0 }}>
                        {r.relevant_entries.map((ent) => (
                          <li key={ent.id} style={{ marginBottom: "0.2rem" }}>
                            [{ent.entry_type}] {ent.title || "Entry"}
                            {ent.organization ? ` · ${ent.organization}` : ""}{" "}
                            <button
                              type="button"
                              className="btn btn-secondary"
                              style={{ padding: "0.1rem 0.45rem", fontSize: "0.75rem" }}
                              onClick={() => handleInspect("entry", ent.id)}
                            >
                              Evidence
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ))
            )}

            {response.total_count > PAGE_SIZE && (
              <div style={{ display: "flex", gap: "0.5rem", marginTop: "1rem" }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={offset === 0 || searching}
                  onClick={() => executeSearch(Math.max(0, offset - PAGE_SIZE))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={offset + PAGE_SIZE >= response.total_count || searching}
                  onClick={() => executeSearch(offset + PAGE_SIZE)}
                >
                  Next
                </button>
              </div>
            )}
          </div>
        )}
      </main>
    </>
  );
}
