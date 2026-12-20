"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { apiFetch, User } from "@/lib/api";

export function NavBar({ user }: { user: User | null }) {
  const router = useRouter();

  async function handleLogout() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } finally {
      router.push("/login");
    }
  }

  return (
    <header
      style={{
        background: "#111C2C",
        borderBottom: "1px solid #1B2A41",
        padding: "0.75rem 1rem",
        color: "#F7F9FC",
      }}
    >
      <div
        style={{
          maxWidth: 960,
          margin: "0 auto",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: "0.5rem",
        }}
      >
        <div style={{ display: "flex", gap: "1.25rem", alignItems: "center" }}>
          <Link href="/" style={{ fontWeight: 700, color: "#FFFFFF", fontSize: "1.05rem" }}>
            RoleBridge
          </Link>
          {user && (
            <Link href="/jobs" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
              Jobs
            </Link>
          )}
          {user &&
            (user.roles.includes("RECRUITER") ||
              user.roles.includes("REVIEWER") ||
              user.roles.includes("ADMIN")) && (
              <>
                <Link href="/search" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Candidate Search
                </Link>
                <Link href="/assessments" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Assessments
                </Link>
                <Link href="/data-workspace" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Data Workspace
                </Link>
                <Link href="/talent-graph" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Talent Graph
                </Link>
                <Link href="/credentials" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Credentials
                </Link>
                <Link href="/workflows" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Workflows & MCP
                </Link>
                <Link href="/evaluations" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  AI Eval & MLOps
                </Link>
                <Link href="/voice" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                  Voice
                </Link>
              </>
            )}
          {user && user.roles.includes("CANDIDATE") && (
            <>
              <Link href="/resumes" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                Resumes
              </Link>
              <Link href="/profile" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                Profile
              </Link>
              <Link href="/credentials" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                Credentials
              </Link>
              <Link href="/assessments" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                Assessments
              </Link>
              <Link href="/voice" style={{ fontSize: "0.9rem", color: "#DCE5F1" }}>
                Voice
              </Link>
            </>
          )}
        </div>
        <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
          {user ? (
            <>
              <span style={{ fontSize: "0.85rem", color: "#cbd5e1" }}>
                {user.email} ({user.roles.join(", ")})
              </span>
              <button
                type="button"
                className="btn"
                style={{ background: "#1e293b", borderColor: "#334155", color: "#f8fafc" }}
                onClick={handleLogout}
              >
                Sign out
              </button>
            </>
          ) : (
            <Link href="/login" className="btn">
              Sign in
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
