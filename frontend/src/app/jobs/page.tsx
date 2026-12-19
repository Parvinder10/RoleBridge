"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiFetch, ApiError, Job, User } from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function JobsListPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([apiFetch<User>("/auth/me"), apiFetch<Job[]>("/jobs")])
      .then(([u, j]) => {
        setUser(u);
        setJobs(j);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
        } else {
          setError(err instanceof Error ? err.message : "Failed to load jobs.");
        }
      })
      .finally(() => setLoading(false));
  }, [router]);

  if (loading) {
    return <main className="container">Loading jobs...</main>;
  }

  const canCreate =
    user && (user.roles.includes("RECRUITER") || user.roles.includes("ADMIN"));

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: "1rem",
          }}
        >
          <h1 style={{ margin: 0 }}>Jobs</h1>
          {canCreate && (
            <Link href="/jobs/new" className="btn">
              New Draft Job
            </Link>
          )}
        </div>

        {error && <div className="error-box">{error}</div>}

        {jobs.length === 0 ? (
          <div className="card">
            <p style={{ margin: 0, color: "#475569" }}>No jobs available yet.</p>
          </div>
        ) : (
          jobs.map((job) => {
            const displayVersion = job.latest_version || job.published_version;
            return (
              <div className="card" key={job.id}>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                  }}
                >
                  <div>
                    <h2 style={{ margin: "0 0 0.25rem 0", fontSize: "1.1rem" }}>
                      <Link href={`/jobs/${job.id}`}>
                        {displayVersion?.title || "Untitled Job"}
                      </Link>
                    </h2>
                    <p style={{ margin: 0, fontSize: "0.875rem", color: "#475569" }}>
                      {displayVersion?.department || "General"} ·{" "}
                      {displayVersion?.location || "Unspecified location"}
                    </p>
                  </div>
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    <span
                      className={`badge ${
                        job.published_version ? "badge-published" : ""
                      }`}
                    >
                      {job.published_version
                        ? `Published v${job.published_version.version_number}`
                        : "Draft"}
                    </span>
                    {displayVersion && (
                      <span className="badge">Latest v{displayVersion.version_number}</span>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </main>
    </>
  );
}
