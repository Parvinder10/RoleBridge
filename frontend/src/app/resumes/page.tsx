"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  apiFetch,
  ApiError,
  ResumeItem,
  uploadResumeFile,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function ResumesPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [resumes, setResumes] = useState<ResumeItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<number>(0);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      const me = await apiFetch<User>("/auth/me");
      setUser(me);
      if (!me.roles.includes("CANDIDATE")) {
        setError("Only candidate accounts can manage personal resume uploads.");
        setResumes([]);
        return;
      }
      const list = await apiFetch<ResumeItem[]>("/resumes");
      setResumes(list);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
      } else {
        setError(err instanceof Error ? err.message : "Failed to load resumes.");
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

  async function handleUpload(e: FormEvent) {
    e.preventDefault();
    if (!selectedFile) {
      setError("Please select a PDF or DOCX file first.");
      return;
    }
    setError(null);
    setSuccessMsg(null);
    setUploading(true);
    setProgress(0);
    try {
      const created = await uploadResumeFile(selectedFile, setProgress);
      setSuccessMsg(`Uploaded and validated "${created.original_filename}".`);
      setSelectedFile(null);
      const input = document.getElementById("resumeFileInput") as HTMLInputElement | null;
      if (input) input.value = "";
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Resume upload failed.");
    } finally {
      setUploading(false);
    }
  }

  async function handleSetActive(resumeId: string) {
    setError(null);
    setSuccessMsg(null);
    setBusyId(resumeId);
    try {
      await apiFetch(`/resumes/${resumeId}/activate`, { method: "POST" });
      setSuccessMsg("Active resume updated.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to set active resume.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(resumeId: string) {
    setError(null);
    setSuccessMsg(null);
    setBusyId(resumeId);
    try {
      await apiFetch(`/resumes/${resumeId}`, { method: "DELETE" });
      setConfirmDeleteId(null);
      setSuccessMsg("Resume deleted.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete resume.");
    } finally {
      setBusyId(null);
    }
  }

  if (loading) {
    return <main className="container">Loading resumes...</main>;
  }

  const isCandidate = user?.roles.includes("CANDIDATE") ?? false;

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Resume Management</h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            Upload a PDF or DOCX resume (max 10 MB, up to 5 active uploads). Files are validated
            and stored privately.
          </p>

          {error && (
            <div className="error-box" role="alert">
              {error}
            </div>
          )}
          {successMsg && (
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
              {successMsg}
            </div>
          )}

          {isCandidate && (
            <form onSubmit={handleUpload}>
              <div className="field">
                <label className="label" htmlFor="resumeFileInput">
                  Select Resume (PDF or DOCX)
                </label>
                <input
                  id="resumeFileInput"
                  type="file"
                  accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                  className="input"
                  onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                  disabled={uploading}
                />
                <p style={{ margin: "0.35rem 0 0 0", fontSize: "0.8rem", color: "#64748B" }}>
                  Individual resumes support PDF and DOCX (max 10 MB). For bulk candidate CSV or spreadsheet imports (up to 10,000+ / 100,000 rows), recruiters use{" "}
                  <Link href="/data-workspace">Data Workspace</Link>.
                </p>
              </div>

              {uploading && (
                <div style={{ marginBottom: "1rem" }}>
                  <div style={{ fontSize: "0.85rem", color: "#64748B", marginBottom: "0.25rem" }}>
                    Uploading: {progress}%
                  </div>
                  <div
                    style={{
                      width: "100%",
                      height: 8,
                      background: "#DCE5F1",
                      borderRadius: 4,
                      overflow: "hidden",
                    }}
                  >
                    <div
                      style={{
                        width: `${progress}%`,
                        height: "100%",
                        background: "#2563EB",
                        transition: "width 0.15s ease",
                      }}
                    />
                  </div>
                </div>
              )}

              <button type="submit" className="btn" disabled={uploading || !selectedFile}>
                {uploading ? "Uploading..." : "Upload Resume"}
              </button>
            </form>
          )}
        </div>

        {isCandidate && (
          <div className="card">
            <h2 style={{ marginTop: 0 }}>Uploaded Resumes ({resumes.length}/5)</h2>
            {resumes.length === 0 ? (
              <p style={{ color: "#64748B", margin: 0 }}>
                No validated resumes uploaded yet.
              </p>
            ) : (
              <div style={{ overflowX: "auto" }}>
                <table
                  style={{
                    width: "100%",
                    borderCollapse: "collapse",
                    fontSize: "0.9rem",
                  }}
                >
                  <thead>
                    <tr style={{ borderBottom: "1px solid #DCE5F1", textAlign: "left" }}>
                      <th style={{ padding: "0.5rem 0.5rem 0.5rem 0" }}>Filename</th>
                      <th style={{ padding: "0.5rem" }}>Type</th>
                      <th style={{ padding: "0.5rem" }}>Size</th>
                      <th style={{ padding: "0.5rem" }}>Uploaded</th>
                      <th style={{ padding: "0.5rem" }}>Status</th>
                      <th style={{ padding: "0.5rem 0 0.5rem 0.5rem", textAlign: "right" }}>
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {resumes.map((r) => (
                      <tr key={r.id} style={{ borderBottom: "1px solid #DCE5F1" }}>
                        <td style={{ padding: "0.65rem 0.5rem 0.65rem 0", fontWeight: 500 }}>
                          {r.original_filename}
                        </td>
                        <td style={{ padding: "0.65rem 0.5rem", textTransform: "uppercase" }}>
                          {r.detected_file_type}
                        </td>
                        <td style={{ padding: "0.65rem 0.5rem", color: "#64748B" }}>
                          {formatBytes(r.file_size_bytes)}
                        </td>
                        <td style={{ padding: "0.65rem 0.5rem", color: "#64748B" }}>
                          {new Date(r.created_at).toLocaleDateString()}
                        </td>
                        <td style={{ padding: "0.65rem 0.5rem" }}>
                          {r.is_active ? (
                            <span className="badge badge-published">Active</span>
                          ) : (
                            <span className="badge">Validated</span>
                          )}
                        </td>
                        <td
                          style={{
                            padding: "0.65rem 0 0.65rem 0.5rem",
                            textAlign: "right",
                            whiteSpace: "nowrap",
                          }}
                        >
                          <Link
                            href={`/resumes/${r.id}`}
                            className="btn btn-secondary"
                            style={{ marginRight: "0.5rem" }}
                          >
                            Review Text
                          </Link>
                          {!r.is_active && (
                            <button
                              type="button"
                              className="btn btn-secondary"
                              style={{ marginRight: "0.5rem" }}
                              disabled={busyId === r.id}
                              onClick={() => handleSetActive(r.id)}
                            >
                              Set Active
                            </button>
                          )}
                          {confirmDeleteId === r.id ? (
                            <>
                              <button
                                type="button"
                                className="btn"
                                style={{ background: "#B91C1C", marginRight: "0.4rem" }}
                                disabled={busyId === r.id}
                                onClick={() => handleDelete(r.id)}
                              >
                                Confirm Delete
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary"
                                disabled={busyId === r.id}
                                onClick={() => setConfirmDeleteId(null)}
                              >
                                Cancel
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-secondary"
                              disabled={busyId === r.id}
                              onClick={() => setConfirmDeleteId(r.id)}
                            >
                              Delete
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </main>
    </>
  );
}
