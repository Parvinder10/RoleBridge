"use client";

import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiFetch, ApiError } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [demoEnabled, setDemoEnabled] = useState(false);
  const [demoBusyRole, setDemoBusyRole] = useState<"recruiter" | "candidate" | null>(null);

  useEffect(() => {
    apiFetch<{ demo_login_enabled: boolean }>("/auth/demo-config")
      .then((cfg) => setDemoEnabled(Boolean(cfg.demo_login_enabled)))
      .catch(() => setDemoEnabled(false));
  }, []);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await apiFetch("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      router.push("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  }

  async function onDemoLogin(role: "recruiter" | "candidate") {
    setError(null);
    setDemoBusyRole(role);
    try {
      await apiFetch("/auth/demo-login", {
        method: "POST",
        body: JSON.stringify({ role }),
      });
      router.push("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Demo login is unavailable.");
    } finally {
      setDemoBusyRole(null);
    }
  }

  return (
    <main className="container" style={{ maxWidth: 440, marginTop: "3rem" }}>
      <div className="card">
        <h1 style={{ marginTop: 0 }}>Sign in to RoleBridge</h1>
        {error && <div className="error-box">{error}</div>}
        <form onSubmit={onSubmit}>
          <div className="field">
            <label className="label" htmlFor="email">
              Email
            </label>
            <input
              id="email"
              type="email"
              className="input"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="password">
              Password
            </label>
            <input
              id="password"
              type="password"
              className="input"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>
          <button type="submit" className="btn" disabled={submitting || demoBusyRole !== null} style={{ width: "100%" }}>
            {submitting ? "Signing in..." : "Sign in"}
          </button>
        </form>
        {demoEnabled && (
          <div
            style={{
              marginTop: "1.25rem",
              paddingTop: "1rem",
              borderTop: "1px solid var(--border)",
            }}
          >
            <p style={{ margin: "0 0 0.5rem 0", fontSize: "0.85rem", fontWeight: 600, color: "var(--midnight-soft)" }}>
              Demo login
            </p>
            <p style={{ margin: "0 0 0.65rem 0", fontSize: "0.8rem", color: "var(--muted)" }}>
              Explore without admin privileges as a recruiter/reviewer or candidate.
            </p>
            <div style={{ display: "grid", gap: "0.5rem" }}>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting || demoBusyRole !== null}
                onClick={() => onDemoLogin("recruiter")}
                style={{ width: "100%" }}
              >
                {demoBusyRole === "recruiter" ? "Signing in..." : "Demo Sign in — Recruiter & Reviewer"}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={submitting || demoBusyRole !== null}
                onClick={() => onDemoLogin("candidate")}
                style={{ width: "100%" }}
              >
                {demoBusyRole === "candidate" ? "Signing in..." : "Demo Sign in — Candidate"}
              </button>
            </div>
          </div>
        )}
        <p style={{ marginTop: "1rem", fontSize: "0.875rem", color: "#475569" }}>
          New candidate? <Link href="/register">Create an account</Link>
        </p>
      </div>
    </main>
  );
}
