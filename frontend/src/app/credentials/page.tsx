"use client";

import { FormEvent, Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  apiFetch,
  ApiError,
  CandidateCredentialItem,
  CredentialDetailResponse,
  ExternalVerificationCheckResponse,
  User,
} from "@/lib/api";
import { NavBar } from "@/components/NavBar";

function CredentialsWorkspaceInner() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [targetCandidateId, setTargetCandidateId] = useState(
    searchParams.get("candidate_id") || ""
  );
  const [credentials, setCredentials] = useState<CandidateCredentialItem[]>([]);
  const [selectedDetail, setSelectedDetail] = useState<CredentialDetailResponse | null>(null);
  const [externalCheck, setExternalCheck] = useState<ExternalVerificationCheckResponse | null>(
    null
  );

  // Create form state
  const [credType, setCredType] = useState("certification");
  const [title, setTitle] = useState("");
  const [issuer, setIssuer] = useState("");
  const [credIdentifier, setCredIdentifier] = useState("");
  const [issueDateText, setIssueDateText] = useState("");
  const [expiryDateText, setExpiryDateText] = useState("");
  const [issuerRef, setIssuerRef] = useState("");
  const [sourceSnippet, setSourceSnippet] = useState("");
  const [consentRecorded, setConsentRecorded] = useState(false);

  // Decision form state
  const [decisionStatus, setDecisionStatus] = useState("verified");
  const [verificationMethod, setVerificationMethod] = useState("document_inspection");
  const [decisionIssuerRef, setDecisionIssuerRef] = useState("");
  const [decisionRationale, setDecisionRationale] = useState("");

  // Dispute / correction state
  const [disputeRationale, setDisputeRationale] = useState("");

  const loadCredentials = useCallback(async (me: User, candId?: string) => {
    setError(null);
    const isPriv =
      me.roles.includes("RECRUITER") ||
      me.roles.includes("REVIEWER") ||
      me.roles.includes("ADMIN");

    if (!isPriv) {
      const list = await apiFetch<CandidateCredentialItem[]>("/credentials/me");
      setCredentials(list);
      return;
    }

    const cid = (candId ?? "").trim();
    if (!cid) {
      setCredentials([]);
      return;
    }
    const list = await apiFetch<CandidateCredentialItem[]>(`/credentials/candidates/${cid}`);
    setCredentials(list);
  }, []);

  useEffect(() => {
    async function init() {
      try {
        const me = await apiFetch<User>("/auth/me");
        setUser(me);
        const initialCid = searchParams.get("candidate_id") || me.candidate_id || "";
        if (initialCid && !targetCandidateId) {
          setTargetCandidateId(initialCid);
        }
        await loadCredentials(me, initialCid);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
        } else {
          setError(err instanceof Error ? err.message : "Failed to load credentials.");
        }
      } finally {
        setLoading(false);
      }
    }
    init();
  }, [loadCredentials, router, searchParams, targetCandidateId]);

  async function handleSelectCredential(id: string) {
    setError(null);
    setExternalCheck(null);
    try {
      const detail = await apiFetch<CredentialDetailResponse>(`/credentials/${id}`);
      setSelectedDetail(detail);
      setDecisionIssuerRef(detail.credential.issuer_reference || "");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load credential detail.");
    }
  }

  async function handleCreateCredential(e: FormEvent) {
    e.preventDefault();
    if (!user) return;
    setError(null);
    setStatusMsg(null);
    const cid = targetCandidateId.trim() || user.candidate_id;
    if (!cid) {
      setError("Candidate ID is required.");
      return;
    }
    try {
      await apiFetch<CandidateCredentialItem>(`/credentials/candidates/${cid}`, {
        method: "POST",
        body: JSON.stringify({
          credential_type: credType,
          title,
          issuer: issuer || null,
          credential_identifier: credIdentifier || null,
          issue_date_text: issueDateText || null,
          expiry_date_text: expiryDateText || null,
          issuer_reference: issuerRef || null,
          source_snippet: sourceSnippet || null,
          consent_recorded: consentRecorded,
        }),
      });
      setTitle("");
      setIssuer("");
      setCredIdentifier("");
      setIssueDateText("");
      setExpiryDateText("");
      setIssuerRef("");
      setSourceSnippet("");
      setStatusMsg("Credential submitted for verification (initial status: pending/evidence_received).");
      await loadCredentials(user, cid);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit credential.");
    }
  }

  async function handleRecordConsent(cred: CandidateCredentialItem) {
    if (!user) return;
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await apiFetch<CandidateCredentialItem>(
        `/credentials/${cred.id}/evidence`,
        {
          method: "POST",
          body: JSON.stringify({
            consent_recorded: true,
            note: "Candidate recorded explicit verification consent.",
          }),
        }
      );
      setStatusMsg(`Consent recorded for ${updated.title}.`);
      await loadCredentials(user, cred.candidate_id);
      await handleSelectCredential(cred.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to record consent.");
    }
  }

  async function handleDecision(e: FormEvent) {
    e.preventDefault();
    if (!user || !selectedDetail) return;
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await apiFetch<CandidateCredentialItem>(
        `/credentials/${selectedDetail.credential.id}/decision`,
        {
          method: "POST",
          body: JSON.stringify({
            new_status: decisionStatus,
            verification_method: verificationMethod,
            issuer_reference: decisionIssuerRef || null,
            rationale: decisionRationale,
            expected_review_version: selectedDetail.credential.review_version,
          }),
        }
      );
      setDecisionRationale("");
      setStatusMsg(`Recorded verification decision: ${updated.status}.`);
      await loadCredentials(user, updated.candidate_id);
      await handleSelectCredential(updated.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to record decision.");
    }
  }

  async function handleExternalCheck() {
    if (!selectedDetail) return;
    setError(null);
    try {
      const res = await apiFetch<ExternalVerificationCheckResponse>(
        `/credentials/${selectedDetail.credential.id}/external-check`,
        { method: "POST" }
      );
      setExternalCheck(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "External check failed.");
    }
  }

  async function handleDispute(e: FormEvent) {
    e.preventDefault();
    if (!user || !selectedDetail) return;
    setError(null);
    setStatusMsg(null);
    try {
      const updated = await apiFetch<CandidateCredentialItem>(
        `/credentials/${selectedDetail.credential.id}/dispute`,
        {
          method: "POST",
          body: JSON.stringify({
            action: "REVERIFICATION_REQUESTED",
            rationale: disputeRationale,
            expected_review_version: selectedDetail.credential.review_version,
          }),
        }
      );
      setDisputeRationale("");
      setStatusMsg(`Re-verification requested; credential status is now ${updated.status}.`);
      await loadCredentials(user, updated.candidate_id);
      await handleSelectCredential(updated.id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit dispute.");
    }
  }

  if (loading) {
    return <main className="container">Loading...</main>;
  }

  const isPrivileged =
    user &&
    (user.roles.includes("RECRUITER") ||
      user.roles.includes("REVIEWER") ||
      user.roles.includes("ADMIN"));

  return (
    <>
      <NavBar user={user} />
      <main className="container">
        <div className="card">
          <h1 style={{ marginTop: 0 }}>Credential Verification</h1>
          <p style={{ color: "#64748B", marginTop: 0 }}>
            Document-extracted education, certifications, and licenses remain unverified until
            supporting evidence, consent, and human verification decisions are recorded.
          </p>

          {error && (
            <div className="error-box" role="alert">
              {error}
            </div>
          )}
          {statusMsg && (
            <div
              role="status"
              style={{
                background: "#ECFDF5",
                border: "1px solid #A7F3D0",
                color: "#065F46",
                padding: "0.65rem 0.9rem",
                borderRadius: 6,
                marginBottom: "1rem",
              }}
            >
              {statusMsg}
            </div>
          )}

          {isPrivileged && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (user) loadCredentials(user, targetCandidateId);
              }}
              style={{ display: "flex", gap: "0.5rem", alignItems: "flex-end", marginBottom: "1rem" }}
            >
              <div className="field" style={{ flex: 1, marginBottom: 0 }}>
                <label className="label" htmlFor="candLookup">
                  Candidate ID
                </label>
                <input
                  id="candLookup"
                  className="input"
                  value={targetCandidateId}
                  onChange={(e) => setTargetCandidateId(e.target.value)}
                  placeholder="Enter candidate UUID"
                />
              </div>
              <button type="submit" className="btn">
                Load Credentials
              </button>
            </form>
          )}
        </div>

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Credential Records ({credentials.length})</h2>
          {credentials.length === 0 ? (
            <p style={{ color: "#64748B" }}>
              No credential records found. Extract a resume profile or submit a credential below.
            </p>
          ) : (
            credentials.map((c) => (
              <div
                key={c.id}
                style={{
                  border: "1px solid #DCE5F1",
                  borderRadius: 6,
                  padding: "0.85rem",
                  marginBottom: "0.65rem",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                  <div>
                    <strong>{c.title}</strong>{" "}
                    <span className="badge">{c.credential_type}</span>{" "}
                    <span className="badge">{c.status}</span>
                    {c.consent_recorded && <span className="badge" style={{ marginLeft: "0.25rem" }}>Consent Recorded</span>}
                    <div style={{ fontSize: "0.85rem", color: "#475569", marginTop: "0.25rem" }}>
                      Issuer: {c.issuer || "Unknown"} · Method: {c.verification_method}
                      {c.credential_identifier ? ` · ID: ${c.credential_identifier}` : ""}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                    {!c.consent_recorded && (
                      <button
                        type="button"
                        className="btn btn-secondary"
                        onClick={() => handleRecordConsent(c)}
                      >
                        Record Consent
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => handleSelectCredential(c.id)}
                    >
                      Inspect / Review
                    </button>
                  </div>
                </div>
                {c.flags_json.length > 0 && (
                  <div style={{ fontSize: "0.78rem", color: "#92400E", marginTop: "0.35rem" }}>
                    Flags: {c.flags_json.join(", ")}
                  </div>
                )}
              </div>
            ))
          )}
        </div>

        {selectedDetail && (
          <div className="card" style={{ borderColor: "#2563EB" }}>
            <h2 style={{ marginTop: 0 }}>
              Verification Detail: {selectedDetail.credential.title}
            </h2>
            <p style={{ fontSize: "0.88rem", color: "#475569" }}>
              Status: <strong>{selectedDetail.credential.status}</strong> · Review Version:{" "}
              <code>{selectedDetail.credential.review_version}</code> · Consent:{" "}
              {selectedDetail.credential.consent_recorded ? "Yes" : "No"}
            </p>
            {selectedDetail.credential.source_snippet && !selectedDetail.credential.evidence_purged && (
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  background: "#F7F9FC",
                  border: "1px solid #DCE5F1",
                  padding: "0.65rem",
                  borderRadius: 6,
                  fontSize: "0.85rem",
                }}
              >
                {selectedDetail.credential.source_snippet}
              </pre>
            )}
            {selectedDetail.credential.evidence_purged && (
              <p style={{ fontSize: "0.85rem", color: "#92400E" }}>
                Source document snippet has been redacted due to resume deletion.
              </p>
            )}

            {isPrivileged && (
              <div style={{ marginTop: "1rem", borderTop: "1px solid #E2E8F0", paddingTop: "1rem" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h3 style={{ marginTop: 0 }}>Reviewer Decision</h3>
                  <button type="button" className="btn btn-secondary" onClick={handleExternalCheck}>
                    Check External Registry
                  </button>
                </div>
                {externalCheck && (
                  <div
                    role="status"
                    style={{
                      background: "#F8FAFC",
                      border: "1px solid #CBD5E1",
                      padding: "0.6rem",
                      borderRadius: 6,
                      marginBottom: "0.75rem",
                      fontSize: "0.85rem",
                    }}
                  >
                    <strong>{externalCheck.provider_name}</strong> ({externalCheck.status}):{" "}
                    {externalCheck.detail}
                  </div>
                )}
                <form onSubmit={handleDecision}>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "0.75rem" }}>
                    <div className="field">
                      <label className="label" htmlFor="decStatus">
                        Decision Status
                      </label>
                      <select
                        id="decStatus"
                        className="select"
                        value={decisionStatus}
                        onChange={(e) => setDecisionStatus(e.target.value)}
                      >
                        <option value="under_review">under_review</option>
                        <option value="verified">verified</option>
                        <option value="rejected">rejected</option>
                        <option value="expired">expired</option>
                        <option value="unable_to_verify">unable_to_verify</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="decMethod">
                        Verification Method
                      </label>
                      <select
                        id="decMethod"
                        className="select"
                        value={verificationMethod}
                        onChange={(e) => setVerificationMethod(e.target.value)}
                      >
                        <option value="document_inspection">document_inspection</option>
                        <option value="manual_review">manual_review</option>
                        <option value="issuer_registry">issuer_registry</option>
                      </select>
                    </div>
                    <div className="field">
                      <label className="label" htmlFor="decIssuerRef">
                        Issuer Reference
                      </label>
                      <input
                        id="decIssuerRef"
                        className="input"
                        value={decisionIssuerRef}
                        onChange={(e) => setDecisionIssuerRef(e.target.value)}
                        placeholder="Registry URL or verification ID"
                      />
                    </div>
                  </div>
                  <div className="field">
                    <label className="label" htmlFor="decRationale">
                      Decision Rationale (min 10 characters)
                    </label>
                    <input
                      id="decRationale"
                      className="input"
                      value={decisionRationale}
                      onChange={(e) => setDecisionRationale(e.target.value)}
                      required
                      minLength={10}
                      placeholder="Explain verification evidence and outcome"
                    />
                  </div>
                  <button type="submit" className="btn">
                    Record Verification Decision
                  </button>
                </form>
              </div>
            )}

            <form
              onSubmit={handleDispute}
              style={{ marginTop: "1rem", borderTop: "1px solid #E2E8F0", paddingTop: "1rem" }}
            >
              <h3 style={{ marginTop: 0 }}>Dispute / Request Re-Verification</h3>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <input
                  className="input"
                  value={disputeRationale}
                  onChange={(e) => setDisputeRationale(e.target.value)}
                  placeholder="Describe correction or re-verification reason"
                  required
                  minLength={5}
                />
                <button type="submit" className="btn btn-secondary">
                  Request Re-Verification
                </button>
              </div>
            </form>

            <h3 style={{ marginTop: "1.25rem" }}>Decision & Audit History</h3>
            {selectedDetail.events.map((ev) => (
              <div
                key={ev.id}
                style={{
                  borderLeft: "3px solid #2563EB",
                  paddingLeft: "0.65rem",
                  marginBottom: "0.5rem",
                  fontSize: "0.85rem",
                }}
              >
                <strong>{ev.action}</strong> ({ev.previous_status || "none"} → {ev.new_status}) ·{" "}
                {ev.actor_role} · {new Date(ev.created_at).toLocaleString()}
                <div style={{ color: "#475569" }}>{ev.rationale}</div>
              </div>
            ))}
          </div>
        )}

        <div className="card">
          <h2 style={{ marginTop: 0 }}>Submit Credential for Verification</h2>
          <form onSubmit={handleCreateCredential}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: "0.75rem" }}>
              <div className="field">
                <label className="label" htmlFor="credType">
                  Type
                </label>
                <select
                  id="credType"
                  className="select"
                  value={credType}
                  onChange={(e) => setCredType(e.target.value)}
                >
                  <option value="certification">certification</option>
                  <option value="education">education</option>
                  <option value="license">license</option>
                  <option value="employment">employment</option>
                  <option value="identity_doc">identity_doc</option>
                </select>
              </div>
              <div className="field">
                <label className="label" htmlFor="credTitle">
                  Qualification / Title
                </label>
                <input
                  id="credTitle"
                  className="input"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  required
                  placeholder="AWS Certified Developer"
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="credIssuer">
                  Issuer / Institution
                </label>
                <input
                  id="credIssuer"
                  className="input"
                  value={issuer}
                  onChange={(e) => setIssuer(e.target.value)}
                  placeholder="Amazon Web Services"
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="credId">
                  Credential Identifier
                </label>
                <input
                  id="credId"
                  className="input"
                  value={credIdentifier}
                  onChange={(e) => setCredIdentifier(e.target.value)}
                  placeholder="AWS-DEV-12345"
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="credIssueDate">
                  Issue Date
                </label>
                <input
                  id="credIssueDate"
                  className="input"
                  value={issueDateText}
                  onChange={(e) => setIssueDateText(e.target.value)}
                  placeholder="2024-01-15"
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="credExpiryDate">
                  Expiry Date (optional)
                </label>
                <input
                  id="credExpiryDate"
                  className="input"
                  value={expiryDateText}
                  onChange={(e) => setExpiryDateText(e.target.value)}
                  placeholder="2027-01-15"
                />
              </div>
            </div>
            <div className="field">
              <label className="label" htmlFor="credIssuerRef">
                Issuer / Verification Reference
              </label>
              <input
                id="credIssuerRef"
                className="input"
                value={issuerRef}
                onChange={(e) => setIssuerRef(e.target.value)}
                placeholder="https://www.credly.com/..."
              />
            </div>
            <div className="field">
              <label className="label" htmlFor="credSnippet">
                Supporting Evidence / Document Note
              </label>
              <input
                id="credSnippet"
                className="input"
                value={sourceSnippet}
                onChange={(e) => setSourceSnippet(e.target.value)}
                placeholder="Certificate excerpt or supporting details"
              />
            </div>
            <label style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.85rem", fontSize: "0.9rem" }}>
              <input
                type="checkbox"
                checked={consentRecorded}
                onChange={(e) => setConsentRecorded(e.target.checked)}
              />
              I consent to verification of this credential record.
            </label>
            <button type="submit" className="btn">
              Submit Credential
            </button>
          </form>
        </div>
      </main>
    </>
  );
}

export default function CredentialsPage() {
  return (
    <Suspense fallback={<main className="container">Loading...</main>}>
      <CredentialsWorkspaceInner />
    </Suspense>
  );
}
