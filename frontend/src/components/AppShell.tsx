"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { apiFetch, User } from "@/lib/api";

interface AppShellProps {
  user: User | null;
  title: string;
  children: React.ReactNode;
}

export function AppShell({ user, title, children }: AppShellProps) {
  const pathname = usePathname();
  const router = useRouter();

  const canManageJobs =
    !!user && (user.roles.includes("RECRUITER") || user.roles.includes("ADMIN"));

  async function handleLogout() {
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } finally {
      router.push("/login");
    }
  }

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Primary navigation">
        <div className="sidebar-brand">
          RoleBridge
          <div style={{ fontSize: "0.7rem", fontWeight: 500, color: "#94A3B8", marginTop: "0.15rem" }}>
            Evidence-Based Recruitment
          </div>
        </div>

        <nav className="sidebar-nav">
          <Link
            href="/"
            className={`sidebar-link ${pathname === "/" ? "active" : ""}`}
          >
            Workspace
          </Link>
          <Link
            href="/jobs"
            className={`sidebar-link ${
              pathname === "/jobs" || (pathname.startsWith("/jobs/") && pathname !== "/jobs/new")
                ? "active"
                : ""
            }`}
          >
            Jobs &amp; Versions
          </Link>
          {canManageJobs && (
            <Link
              href="/jobs/new"
              className={`sidebar-link ${pathname === "/jobs/new" ? "active" : ""}`}
            >
              Create Draft Job
            </Link>
          )}
        </nav>

        {user && (
          <div className="sidebar-footer">
            <div style={{ color: "#E2E8F0", fontWeight: 500, wordBreak: "break-word" }}>
              {user.email}
            </div>
            <div className="mono" style={{ marginTop: "0.2rem", color: "#94A3B8" }}>
              {user.roles.join(", ")}
            </div>
          </div>
        )}
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div style={{ fontFamily: "var(--font-manrope), sans-serif", fontWeight: 600, fontSize: "0.95rem" }}>
            {title}
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
            {user ? (
              <button type="button" className="btn btn-secondary" onClick={handleLogout}>
                Sign out
              </button>
            ) : (
              <Link href="/login" className="btn btn-secondary">
                Sign in
              </Link>
            )}
          </div>
        </header>

        <main className="workspace">{children}</main>
      </div>
    </div>
  );
}
