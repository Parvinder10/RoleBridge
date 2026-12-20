"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { NavBar } from "@/components/NavBar";
import {
  ApiError,
  Job,
  RoleFitMatch,
  SkillDemandItem,
  SubjectGraphProfile,
  User,
  apiFetch,
  discoverRelatedSkills,
  getJobRoleMatches,
  getSkillDemandAnalytics,
  getSubjectGraphProfile,
  syncTalentGraph,
} from "@/lib/api";

export default function TalentGraphPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedJobVersionId, setSelectedJobVersionId] = useState("");
  const [minYears, setMinYears] = useState("");
  const [matches, setMatches] = useState<RoleFitMatch[]>([]);
  const [subjectProfile, setSubjectProfile] = useState<SubjectGraphProfile | null>(null);
  const [demandItems, setDemandItems] = useState<SkillDemandItem[]>([]);
  const [topEmployers, setTopEmployers] = useState<Array<{ employer: string; talent_count: number }>>([]);
  const [skillQuery, setSkillQuery] = useState("PostgreSQL");
  const [relatedSkills, setRelatedSkills] = useState<
    Array<{ skill_name: string; relationship: string; provenance_status: string; co_occurrence_count: number }>
  >([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function refreshAnalytics(jvId: string) {
    const [demand, rel] = await Promise.all([
      getSkillDemandAnalytics(),
      discoverRelatedSkills(skillQuery),
    ]);
    setDemandItems(demand.items);
    setTopEmployers(demand.top_employers);
    setRelatedSkills(rel.related_skills);
    if (jvId) {
      const m = await getJobRoleMatches(jvId, { min_years: minYears || undefined });
      setMatches(m.items);
    }
  }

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
        const demand = await getSkillDemandAnalytics();
        if (!active) return;
        setDemandItems(demand.items);
        setTopEmployers(demand.top_employers);
        if (firstJv) {
          const m = await getJobRoleMatches(firstJv);
          if (active) setMatches(m.items);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.push("/login");
          return;
        }
        if (active) setError(err instanceof Error ? err.message : "Failed to load Talent Graph.");
      }
    }
    void init();
    return () => {
      active = false;
    };
  }, [router]);

  async function handleSyncGraph() {
    setError(null);
    try {
      const res = await syncTalentGraph();
      setNotice(`Synced Talent Graph (${res.nodes_upserted} nodes, ${res.edges_upserted} edges).`);
      await refreshAnalytics(selectedJobVersionId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Graph sync failed.");
    }
  }

  return (
    <div style={{ minHeight: "100vh", background: "#0B1220", color: "#F7F9FC" }}>
      <NavBar user={user} />
      <main style={{ maxWidth: 1120, margin: "0 auto", padding: "1.5rem 1rem", display: "grid", gap: "1.25rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.75rem" }}>
          <div>
            <h1 style={{ fontSize: "1.45rem", fontWeight: 700 }}>PostgreSQL Talent Graph & Intelligence</h1>
            <p style={{ color: "#94A3B8", fontSize: "0.88rem" }}>
              Provenance-aware relationships between candidates, workspace records, skills, employers, qualifications, and job requirements.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleSyncGraph()}
            style={{ padding: "0.45rem 0.95rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 6, cursor: "pointer" }}
          >
            Synchronize Talent Graph
          </button>
        </div>

        {error && <div role="alert" style={{ background: "#3B1219", border: "1px solid #991B1B", color: "#FECACA", padding: "0.65rem 1rem", borderRadius: 6 }}>{error}</div>}
        {notice && <div style={{ background: "#0F2942", border: "1px solid #2563EB", color: "#DBEAFE", padding: "0.65rem 1rem", borderRadius: 6 }}>{notice}</div>}

        {/* Candidate-to-Role Matching */}
        <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
          <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.6rem" }}>Explainable Candidate-to-Role Matching & Skill Gaps</h2>
          <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap", marginBottom: "0.85rem" }}>
            <select
              value={selectedJobVersionId}
              onChange={(e) => {
                setSelectedJobVersionId(e.target.value);
                void getJobRoleMatches(e.target.value, { min_years: minYears || undefined }).then((m) => setMatches(m.items));
              }}
              style={{ flex: 1, minWidth: 220, padding: "0.45rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 6 }}
            >
              {jobs.map((j) => (
                <option key={j.id} value={j.published_version?.id}>
                  {j.published_version?.title} (v{j.published_version?.version_number})
                </option>
              ))}
            </select>
            <input
              type="number"
              placeholder="Min years exp"
              value={minYears}
              onChange={(e) => setMinYears(e.target.value)}
              style={{ width: 130, padding: "0.45rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 6 }}
            />
            <button
              type="button"
              onClick={() => selectedJobVersionId && void getJobRoleMatches(selectedJobVersionId, { min_years: minYears || undefined }).then((m) => setMatches(m.items))}
              style={{ padding: "0.45rem 0.85rem", background: "#1E293B", color: "#FFF", border: "1px solid #334155", borderRadius: 6, cursor: "pointer" }}
            >
              Evaluate Role Fit
            </button>
          </div>

          {matches.length === 0 ? (
            <p style={{ color: "#94A3B8", fontSize: "0.88rem" }}>No matching candidates/records found for the selected filters.</p>
          ) : (
            <div style={{ display: "grid", gap: "0.65rem" }}>
              {matches.map((m) => (
                <div key={m.subject_id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.75rem", borderRadius: 6, fontSize: "0.85rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                    <strong>
                      {m.full_name} ({m.subject_type}) — {m.current_title || "No title"} {m.employer ? `@ ${m.employer}` : ""}
                    </strong>
                    <button
                      type="button"
                      onClick={() => void getSubjectGraphProfile(m.subject_id).then(setSubjectProfile)}
                      style={{ color: "#60A5FA", background: "transparent", border: "none", cursor: "pointer" }}
                    >
                      Inspect Graph Profile
                    </button>
                  </div>
                  <div style={{ color: "#CBD5E1", marginTop: 4 }}>{m.explanation}</div>
                  {m.missing_required_skills.length > 0 && (
                    <div style={{ color: "#FCA5A5", marginTop: 3 }}>Skill Gaps: {m.missing_required_skills.join(", ")}</div>
                  )}
                  {m.related_skill_hints.length > 0 && (
                    <div style={{ color: "#FCD34D", marginTop: 3 }}>
                      Related Skill Advisory (INFERRED, non-equivalent): {m.related_skill_hints.map((h) => `${h.required_skill} <- ${h.related_candidate_skills.join("/")}`).join("; ")}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {subjectProfile && (
          <section style={{ background: "#111C2C", border: "1px solid #2563EB", padding: "1rem", borderRadius: 8, fontSize: "0.85rem" }}>
            <h3 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>
              Graph Profile: {subjectProfile.label} ({subjectProfile.total_edges} provenance edges)
            </h3>
            <div>Skills: {subjectProfile.skills.map((s) => `${s.target_label} [${s.provenance_status}]`).join(", ") || "None"}</div>
            <div>Employers: {subjectProfile.employers.map((s) => `${s.target_label} [${s.provenance_status}]`).join(", ") || "None"}</div>
            <div>Qualifications: {subjectProfile.qualifications.map((s) => `${s.target_label} [${s.provenance_status}]`).join(", ") || "None"}</div>
          </section>
        )}

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: "1rem" }}>
          <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
            <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>Related Skill Discovery</h2>
            <div style={{ display: "flex", gap: "0.5rem", marginBottom: "0.6rem" }}>
              <input value={skillQuery} onChange={(e) => setSkillQuery(e.target.value)} style={{ flex: 1, padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
              <button type="button" onClick={() => void discoverRelatedSkills(skillQuery).then((r) => setRelatedSkills(r.related_skills))} style={{ padding: "0.4rem 0.8rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 4, cursor: "pointer" }}>
                Discover
              </button>
            </div>
            {relatedSkills.map((rs, idx) => (
              <div key={idx} style={{ fontSize: "0.84rem", padding: "0.2rem 0" }}>
                {rs.skill_name} — <span style={{ color: "#94A3B8" }}>{rs.relationship} ({rs.provenance_status})</span>
              </div>
            ))}
          </section>

          <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
            <h2 style={{ fontSize: "1rem", fontWeight: 600, marginBottom: "0.5rem" }}>Skill Demand vs Supply Gap</h2>
            {demandItems.slice(0, 8).map((d) => (
              <div key={d.skill_name} style={{ fontSize: "0.84rem", display: "flex", justifyContent: "space-between", padding: "0.2rem 0" }}>
                <span>{d.skill_name}</span>
                <span style={{ color: "#94A3B8" }}>Demand: {d.required_demand_count} • Supply: {d.total_supply} • Gap: {d.supply_gap}</span>
              </div>
            ))}
            {topEmployers.length > 0 && (
              <div style={{ marginTop: "0.6rem", fontSize: "0.8rem", color: "#CBD5E1" }}>
                Top Employers: {topEmployers.slice(0, 5).map((e) => `${e.employer} (${e.talent_count})`).join(", ")}
              </div>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}
