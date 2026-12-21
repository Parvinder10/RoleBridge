"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiFetch, User } from "@/lib/api";
import { NavBar } from "@/components/NavBar";

export default function HomePage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiFetch<User>("/auth/me")
      .then((u) => setUser(u))
      .catch(() => router.replace("/login"))
      .finally(() => setLoading(false));
  }, [router]);

  if (loading) {
    return <main className="container">Loading session...</main>;
  }

  if (!user) {
    return null;
  }

  const canManageJobs =
    user.roles.includes("RECRUITER") || user.roles.includes("ADMIN");

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>RoleBridge Workspace</h1>
          <p style={{ color: "#475569" }}>
            Signed in as <strong>{user.email}</strong> with role{" "}
            <span className="badge">{user.roles.join(", ")}</span>.
          </p>
          {user.candidate_id && (
            <p style={{ fontSize: "0.875rem", color: "#475569" }}>
              Linked Candidate Profile ID: <code>{user.candidate_id}</code>
            </p>
          )}
          <div style={{ display: "flex", gap: "0.75rem", marginTop: "1rem", flexWrap: "wrap" }}>
            <Link href="/jobs" className="btn">
              View Jobs
            </Link>
            {user.roles.includes("CANDIDATE") && (
              <>
                <Link href="/resumes" className="btn btn-secondary">
                  Manage Resumes
                </Link>
                <Link href="/profile" className="btn btn-secondary">
                  Structured Profile
                </Link>
              </>
            )}
            {canManageJobs && (
              <>
                <Link href="/jobs/new" className="btn btn-secondary">
                  Create Draft Job
                </Link>
                <Link href="/search" className="btn btn-secondary">
                  Candidate Search
                </Link>
                <Link href="/data-workspace" className="btn btn-secondary">
                  CSV Import & Data Workspace
                </Link>
              </>
            )}
          </div>
        </div>
      </main>
    </>
  );
}
