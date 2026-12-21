"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { apiFetch, ApiError, Job, JobVersion, User } from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function JobDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const jobId = params.id;

  const [user, setUser] = useState<User | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [versions, setVersions] = useState<JobVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Draft edit form state
  const [editTitle, setEditTitle] = useState("");
  const [editLocation, setEditLocation] = useState("");
  const [editDescription, setEditDescription] = useState("");

  const loadData = useCallback(async () => {
    try {
      const [u, j, vers] = await Promise.all([
        apiFetch<User>("/auth/me"),
        apiFetch<Job>(`/jobs/${jobId}`),
        apiFetch<JobVersion[]>(`/jobs/${jobId}/versions`),
      ]);
      setUser(u);
      setJob(j);
      setVersions(vers);
      const latest = vers[0];
      if (latest) {
        setEditTitle(latest.title);
        setEditLocation(latest.location || "");
        setEditDescription(latest.description_text);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      } else {
        setError(err instanceof Error ? err.message : "Failed to load job.");
      }
    } finally {
      setLoading(false);
    }
  }, [jobId, router]);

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

  const canManage =
    user && (user.roles.includes("RECRUITER") || user.roles.includes("ADMIN"));
  const latestVersion = versions[0] || null;

  async function handleSaveDraft(e: FormEvent) {
    e.preventDefault();
    if (!latestVersion || latestVersion.is_published) return;
    setError(null);
    setBusy(true);
    try {
      await apiFetch(`/jobs/${jobId}/versions/${latestVersion.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: editTitle,
          location: editLocation || null,
          description_text: editDescription,
        }),
      });
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update draft.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePublish(versionId: string) {
    setError(null);
    setBusy(true);
    try {
      await apiFetch(`/jobs/${jobId}/versions/${versionId}/publish`, {
        method: "POST",
      });
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to publish version.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateNewVersion() {
    setError(null);
    setBusy(true);
    try {
      await apiFetch(`/jobs/${jobId}/versions`, { method: "POST" });
      await loadData();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to create new version."
      );
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return <main className="container">Loading job...</main>;
  }

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        {error && <div className="error-box">{error}</div>}

        {job && latestVersion && (
          <div className="card">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <h1 style={{ margin: 0 }}>{latestVersion.title}</h1>
              <span
                className={`badge ${
                  latestVersion.is_published ? "badge-published" : ""
                }`}
              >
                v{latestVersion.version_number} ·{" "}
                {latestVersion.is_published ? "Published (Immutable)" : "Draft"}
              </span>
            </div>
            <p style={{ color: "#475569" }}>
              {latestVersion.department || "General"} ·{" "}
              {latestVersion.location || "Unspecified location"}
            </p>
            <p>{latestVersion.description_text}</p>

            <h3>Requirements</h3>
            {latestVersion.requirements.length === 0 ? (
              <p style={{ color: "#475569" }}>No structured requirements attached.</p>
            ) : (
              <ul>
                {latestVersion.requirements.map((r, i) => (
                  <li key={r.id || i}>
                    <strong>[{r.priority.toUpperCase()}]</strong> {r.label} (
                    {r.requirement_type}
                    {r.min_years ? `, min ${r.min_years} yrs` : ""})
                  </li>
                ))}
              </ul>
            )}

            {canManage && !latestVersion.is_published && (
              <div style={{ marginTop: "1.5rem", borderTop: "1px solid #e2e8f0", paddingTop: "1rem" }}>
                <h3>Edit Draft (v{latestVersion.version_number})</h3>
                <form onSubmit={handleSaveDraft}>
                  <div className="field">
                    <label className="label" htmlFor="editTitle">Title</label>
                    <input
                      id="editTitle"
                      className="input"
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      required
                    />
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="editLocation">Location</label>
                    <input
                      id="editLocation"
                      className="input"
                      value={editLocation}
                      onChange={(e) => setEditLocation(e.target.value)}
                    />
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="editDescription">Description</label>
                    <textarea
                      id="editDescription"
                      className="textarea"
                      rows={3}
                      value={editDescription}
                      onChange={(e) => setEditDescription(e.target.value)}
                      required
                    />
                  </div>
                  <div style={{ display: "flex", gap: "0.75rem" }}>
                    <button type="submit" className="btn btn-secondary" disabled={busy}>
                      Save Draft
                    </button>
                    <button
                      type="button"
                      className="btn"
                      disabled={busy}
                      onClick={() => handlePublish(latestVersion.id)}
                    >
                      Publish v{latestVersion.version_number}
                    </button>
                  </div>
                </form>
              </div>
            )}

            {canManage && latestVersion.is_published && (
              <div style={{ marginTop: "1rem" }}>
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={handleCreateNewVersion}
                >
                  Create New Draft Version (v{latestVersion.version_number + 1})
                </button>
              </div>
            )}
          </div>
        )}

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Version History</h2>
          {versions.map((v) => (
            <div
              key={v.id}
              style={{
                padding: "0.75rem 0",
                borderBottom: "1px solid #e2e8f0",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
              }}
            >
              <div>
                <strong>v{v.version_number}</strong> — {v.title} (
                {v.location || "Unspecified"})
                <div style={{ fontSize: "0.8rem", color: "#475569" }}>
                  Created: {new Date(v.created_at).toLocaleString()}
                  {v.published_at
                    ? ` · Published: ${new Date(v.published_at).toLocaleString()}`
                    : ""}
                </div>
              </div>
              <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                {canManage && v.is_published && (
                  <Link
                    href={`/assessments?job_version_id=${v.id}`}
                    className="btn btn-secondary"
                    style={{ padding: "0.25rem 0.6rem", fontSize: "0.8rem" }}
                  >
                    Assess Candidates
                  </Link>
                )}
                <span className={`badge ${v.is_published ? "badge-published" : ""}`}>
                  {v.is_published ? "Published" : "Draft"}
                </span>
              </div>
            </div>
          ))}
        </div>
      </main>
    </>
  );
}
