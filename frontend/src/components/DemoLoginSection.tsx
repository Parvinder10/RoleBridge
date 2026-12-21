"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { apiFetch, ApiError } from "@/lib/api";

type DemoRole = "recruiter" | "candidate";

const DEMO_OPTIONS: ReadonlyArray<{ role: DemoRole; label: string }> = [
  { role: "recruiter", label: "Demo Sign in — Recruiter & Reviewer" },
  { role: "candidate", label: "Demo Sign in — Candidate" },
];

interface DemoLoginSectionProps {
  disabled: boolean;
  onError: (message: string | null) => void;
  onBusyChange?: (busy: boolean) => void;
}

export function DemoLoginSection({
  disabled,
  onError,
  onBusyChange,
}: DemoLoginSectionProps) {
  const router = useRouter();
  const [demoEnabled, setDemoEnabled] = useState(false);
  const [busyRole, setBusyRole] = useState<DemoRole | null>(null);

  useEffect(() => {
    let active = true;
    apiFetch<{ demo_login_enabled: boolean }>("/auth/demo-config")
      .then((cfg) => {
        if (active) setDemoEnabled(Boolean(cfg.demo_login_enabled));
      })
      .catch(() => {
        if (active) setDemoEnabled(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (!demoEnabled) {
    return null;
  }

  async function handleDemoLogin(role: DemoRole) {
    onError(null);
    setBusyRole(role);
    onBusyChange?.(true);
    try {
      await apiFetch("/auth/demo-login", {
        method: "POST",
        body: JSON.stringify({ role }),
      });
      router.push("/");
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Demo login is unavailable.");
    } finally {
      setBusyRole(null);
      onBusyChange?.(false);
    }
  }

  return (
    <div
      style={{
        marginTop: "1.25rem",
        paddingTop: "1rem",
        borderTop: "1px solid var(--border)",
      }}
    >
      <p
        style={{
          margin: "0 0 0.5rem 0",
          fontSize: "0.85rem",
          fontWeight: 600,
          color: "var(--midnight-soft)",
        }}
      >
        Instant Demo Login
      </p>
      <p style={{ margin: "0 0 0.65rem 0", fontSize: "0.8rem", color: "var(--muted)" }}>
        Explore immediately without creating an account or granting admin privileges.
      </p>
      <div style={{ display: "grid", gap: "0.5rem" }}>
        {DEMO_OPTIONS.map((opt) => (
          <button
            key={opt.role}
            type="button"
            className="btn btn-secondary"
            disabled={disabled || busyRole !== null}
            onClick={() => handleDemoLogin(opt.role)}
            style={{ width: "100%" }}
          >
            {busyRole === opt.role ? "Signing in..." : opt.label}
          </button>
        ))}
      </div>
    </div>
  );
}
