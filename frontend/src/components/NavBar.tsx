"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { apiFetch, User } from "@/lib/api";

export function NavBar({ user }: { user: User | null }) {
  const router = useRouter();
  const pathname = usePathname();
  const navCls = (href: string) =>
    pathname === href || (href !== "/" && pathname.startsWith(`${href}/`))
      ? "nav-link nav-link-active"
      : "nav-link";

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
        <div style={{ display: "flex", gap: "0.4rem", alignItems: "center", flexWrap: "wrap" }}>
          <Link href="/" className={navCls("/")} style={{ fontWeight: 700, color: "#FFFFFF", fontSize: "1.05rem" }}>
            RoleBridge
          </Link>
          {user && (
            <Link href="/jobs" className={navCls("/jobs")}>
              Jobs
            </Link>
          )}
          {user &&
            (user.roles.includes("RECRUITER") ||
              user.roles.includes("REVIEWER") ||
              user.roles.includes("ADMIN")) && (
              <>
                <Link href="/search" className={navCls("/search")}>
                  Candidate Search
                </Link>
                <Link href="/assessments" className={navCls("/assessments")}>
                  Assessments
                </Link>
                <Link href="/data-workspace" className={navCls("/data-workspace")}>
                  Data Workspace
                </Link>
                <Link href="/talent-graph" className={navCls("/talent-graph")}>
                  Talent Graph
                </Link>
                <Link href="/credentials" className={navCls("/credentials")}>
                  Credentials
                </Link>
                <Link href="/workflows" className={navCls("/workflows")}>
                  Workflows & MCP
                </Link>
                <Link href="/evaluations" className={navCls("/evaluations")}>
                  AI Eval & MLOps
                </Link>
                <Link href="/voice" className={navCls("/voice")}>
                  Voice
                </Link>
              </>
            )}
          {user && user.roles.includes("CANDIDATE") && (
            <>
              <Link href="/resumes" className={navCls("/resumes")}>
                Resumes
              </Link>
              <Link href="/profile" className={navCls("/profile")}>
                Profile
              </Link>
              <Link href="/credentials" className={navCls("/credentials")}>
                Credentials
              </Link>
              <Link href="/assessments" className={navCls("/assessments")}>
                Assessments
              </Link>
              <Link href="/voice" className={navCls("/voice")}>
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
                className="btn btn-nav"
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
