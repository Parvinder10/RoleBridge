"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { NavBar } from "@/components/NavBar";
import {
  API_BASE,
  ApiError,
  ContractCompatibilityResult,
  ContractEntityType,
  ContractValidationResult,
  DataContractItem,
  DataExportItem,
  DataImportItem,
  DataImportRowItem,
  DataLineageEventItem,
  EtlAnalytics,
  ImportPreview,
  IntegrationConnectionItem,
  IntegrationObservabilityMetrics,
  TalentRecordItem,
  User,
  WebhookDeliveryItem,
  apiFetch,
  bulkDeleteWorkspaceRecords,
  bulkUpdateWorkspaceRecords,
  cancelImportRun,
  checkContractCompatibility,
  createWorkspaceRecord,
  deleteIntegrationConnection,
  executeImportDataset,
  getEtlAnalytics,
  getIntegrationObservabilityMetrics,
  listDataContracts,
  listDataLineage,
  listImportFailedRows,
  listImportHistory,
  listIntegrationConnections,
  listWebhookDeliveries,
  listWorkspaceExports,
  listWorkspaceRecords,
  pasteWorkspaceRows,
  publishContractVersion,
  requestWorkspaceExport,
  retryImportFailures,
  switchImportSheet,
  syncIntegrationConnection,
  uploadImportPreview,
  upsertIntegrationConnection,
  validateImportDataset,
  validateRecordsAgainstContract,
} from "@/lib/api";

const CANONICAL_TARGETS = [
  "",
  "external_key",
  "full_name",
  "email",
  "current_title",
  "employer",
  "location",
  "years_experience",
  "skills",
  "qualifications",
  "certifications",
  "projects",
  "availability_date",
  "record_status",
];

type TabKey = "grid" | "import" | "etl" | "contracts" | "lineage" | "integrations";

export default function DataWorkspacePage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [tab, setTab] = useState<TabKey>("grid");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Grid state (server-side paginated)
  const [records, setRecords] = useState<TalentRecordItem[]>([]);
  const [total, setTotal] = useState(0);
  const [limit] = useState(25);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [sortBy, setSortBy] = useState("created_at");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("desc");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [dirtyEdits, setDirtyEdits] = useState<
    Record<string, { expected_version: number; changes: Record<string, unknown> }>
  >({});
  const [visibleCols, setVisibleCols] = useState<Record<string, boolean>>({
    email: true,
    current_title: true,
    employer: true,
    location: true,
    years_experience: true,
    skills: true,
    record_status: true,
  });

  // Modals / Drawers
  const [showNewForm, setShowNewForm] = useState(false);
  const [newName, setNewName] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newEmployer, setNewEmployer] = useState("");
  const [newLocation, setNewLocation] = useState("");
  const [newYears, setNewYears] = useState("3");
  const [newSkills, setNewSkills] = useState("Python, PostgreSQL");

  const [pasteText, setPasteText] = useState("");
  const [bulkStatusVal, setBulkStatusVal] = useState("ACTIVE");
  const [findText, setFindText] = useState("");
  const [replaceText, setReplaceText] = useState("");
  const [deletePreviewCount, setDeletePreviewCount] = useState<number | null>(null);

  // Exports
  const [exportsList, setExportsList] = useState<DataExportItem[]>([]);
  const [exportFormat, setExportFormat] = useState<"csv" | "xlsx" | "json" | "jsonl">("csv");
  const [includeSensitive, setIncludeSensitive] = useState(false);

  // Import Wizard
  const [importFile, setImportFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [importMode, setImportMode] = useState<"upsert" | "insert_only" | "update_only">("upsert");
  const [uniqueKey, setUniqueKey] = useState<"external_key" | "email">("external_key");
  const [validationResult, setValidationResult] = useState<{
    total_checked: number;
    valid_rows: number;
    invalid_rows: number;
    duplicate_rows: number;
    missing_required_fields: string[];
    can_proceed: boolean;
  } | null>(null);
  const [importsHistory, setImportsHistory] = useState<DataImportItem[]>([]);
  const [inspectedImportId, setInspectedImportId] = useState<string | null>(null);
  const [failedRows, setFailedRows] = useState<DataImportRowItem[]>([]);

  // ETL Analytics
  const [analytics, setAnalytics] = useState<EtlAnalytics | null>(null);

  // Data Contracts
  const [contracts, setContracts] = useState<DataContractItem[]>([]);
  const [contractsLoading, setContractsLoading] = useState(false);
  const [contractEntity, setContractEntity] = useState<ContractEntityType>("candidate");
  const [contractSampleJson, setContractSampleJson] = useState<string>(
    '[{"external_key": "cand-101", "full_name": "Jordan Lee", "years_experience": 5, "skills": ["Python", "PostgreSQL"]}]'
  );
  const [contractValidation, setContractValidation] = useState<ContractValidationResult | null>(null);
  const [compatFieldName, setCompatFieldName] = useState("source_system");
  const [compatFieldRequired, setCompatFieldRequired] = useState(false);
  const [compatMode, setCompatMode] = useState<"BACKWARD" | "STRICT">("BACKWARD");
  const [compatResult, setCompatResult] = useState<ContractCompatibilityResult | null>(null);

  // Data Lineage & Observability
  const [lineageEvents, setLineageEvents] = useState<DataLineageEventItem[]>([]);
  const [lineageMetrics, setLineageMetrics] = useState<IntegrationObservabilityMetrics | null>(null);
  const [lineageSourceFilter, setLineageSourceFilter] = useState("");
  const [lineageLoading, setLineageLoading] = useState(false);

  // External Integrations & Webhooks
  const [connections, setConnections] = useState<IntegrationConnectionItem[]>([]);
  const [webhookDeliveries, setWebhookDeliveries] = useState<WebhookDeliveryItem[]>([]);
  const [integrationsLoading, setIntegrationsLoading] = useState(false);
  const [connProviderKey, setConnProviderKey] = useState("greenhouse_ats");
  const [connDisplayName, setConnDisplayName] = useState("Greenhouse ATS Webhook");
  const [connAdapterType, setConnAdapterType] = useState<
    "ats_rest" | "webhook_inbound" | "webhook_outbound" | "storage" | "registry"
  >("webhook_inbound");
  const [connAuthMode, setConnAuthMode] = useState<
    "hmac_webhook" | "bearer_env" | "api_key_env" | "none"
  >("hmac_webhook");
  const [connEndpointUrl, setConnEndpointUrl] = useState("");
  const [connSecretEnvVar, setConnSecretEnvVar] = useState("ROLEBRIDGE_GREENHOUSE_SECRET");
  const [connEnabled, setConnEnabled] = useState(true);

  const loadGrid = useCallback(async () => {
    const page = await listWorkspaceRecords({
      limit,
      offset,
      search,
      record_status: statusFilter,
      sort_by: sortBy,
      sort_dir: sortDir,
    });
    setRecords(page.items);
    setTotal(page.total);
  }, [limit, offset, search, statusFilter, sortBy, sortDir]);

  useEffect(() => {
    let active = true;
    async function init() {
      try {
        const me = await apiFetch<User>("/auth/me");
        if (!active) return;
        setUser(me);
        await loadGrid();
        const [exps, imps] = await Promise.all([listWorkspaceExports(), listImportHistory()]);
        if (active) {
          setExportsList(exps);
          setImportsHistory(imps);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.push("/login");
          return;
        }
        if (active) {
          setError(err instanceof Error ? err.message : "Failed to load Data Workspace.");
        }
      }
    }
    void init();
    return () => {
      active = false;
    };
  }, [router, loadGrid]);

  function queueCellEdit(rec: TalentRecordItem, field: string, value: unknown) {
    setDirtyEdits((prev) => {
      const existing = prev[rec.id] || { expected_version: rec.version, changes: {} };
      return {
        ...prev,
        [rec.id]: {
          expected_version: rec.version,
          changes: { ...existing.changes, [field]: value },
        },
      };
    });
  }

  async function handleSaveDirtyEdits() {
    const batch = Object.entries(dirtyEdits).map(([id, entry]) => ({
      id,
      expected_version: entry.expected_version,
      changes: entry.changes,
    }));
    if (batch.length === 0) return;
    setError(null);
    try {
      const res = await bulkUpdateWorkspaceRecords({ batch_edits: batch });
      setDirtyEdits({});
      setNotice(`Saved ${res.updated_count} edited record(s).`);
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save cell edits.");
    }
  }

  async function handleCreateRow(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await createWorkspaceRecord({
        full_name: newName,
        email: newEmail || null,
        current_title: newTitle || null,
        employer: newEmployer || null,
        location: newLocation || null,
        years_experience: newYears ? Number(newYears) : null,
        skills: newSkills
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean),
      });
      setNewName("");
      setNewEmail("");
      setShowNewForm(false);
      setNotice("Created normalized workspace record and synced Talent Graph.");
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create record.");
    }
  }

  async function handlePasteRows() {
    if (!pasteText.trim()) return;
    setError(null);
    try {
      const res = await pasteWorkspaceRows(pasteText, "tsv");
      setPasteText("");
      setNotice(`Imported ${res.inserted_count} pasted row(s).`);
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to paste rows.");
    }
  }

  async function handleBulkStatus() {
    if (selectedIds.length === 0) return;
    setError(null);
    try {
      const res = await bulkUpdateWorkspaceRecords({
        record_ids: selectedIds,
        updates: { record_status: bulkStatusVal },
      });
      setNotice(`Updated status on ${res.updated_count} selected record(s).`);
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk update failed.");
    }
  }

  async function handleFindReplace() {
    if (selectedIds.length === 0 || !findText) return;
    setError(null);
    try {
      const res = await bulkUpdateWorkspaceRecords({
        record_ids: selectedIds,
        find_replace: { field: "current_title", find_text: findText, replace_text: replaceText },
      });
      setNotice(`Applied Find & Replace across ${res.updated_count} record(s).`);
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Find & Replace failed.");
    }
  }

  async function handleBulkDelete(confirm: boolean) {
    if (selectedIds.length === 0) return;
    setError(null);
    try {
      const res = await bulkDeleteWorkspaceRecords(selectedIds, confirm);
      if (!confirm) {
        setDeletePreviewCount(res.affected_count);
      } else {
        setDeletePreviewCount(null);
        setSelectedIds([]);
        setNotice(`Archived ${res.affected_count} record(s) and updated Talent Graph.`);
        await loadGrid();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk delete failed.");
    }
  }

  async function handleExport() {
    setError(null);
    try {
      await requestWorkspaceExport({
        export_format: exportFormat,
        selected_ids: selectedIds.length > 0 ? selectedIds : undefined,
        search: search || undefined,
        record_status: statusFilter || undefined,
        include_sensitive: includeSensitive,
        run_immediately: true,
      });
      const exps = await listWorkspaceExports();
      setExportsList(exps);
      setNotice(`Generated ${exportFormat.toUpperCase()} export ready for download.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Export failed.");
    }
  }

  async function handlePreviewUpload(e: FormEvent) {
    e.preventDefault();
    if (!importFile) return;
    setError(null);
    setValidationResult(null);
    try {
      const res = await uploadImportPreview(importFile);
      setPreview(res);
      setMapping(res.suggested_mapping);
      setNotice(`Previewed ${res.original_filename} (${res.estimated_total_rows} rows).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload preview failed.");
    }
  }

  async function handleExecuteImport() {
    if (!preview) return;
    setError(null);
    try {
      const res = await executeImportDataset(preview.id, {
        sheet_name: preview.sheet_name,
        mapping,
        import_mode: importMode,
        unique_key: uniqueKey,
        on_invalid: "skip",
        run_immediately: true,
      });
      setNotice(
        `Import finished (${res.status}): ${res.inserted_rows} inserted, ${res.updated_rows} updated, ${res.failed_rows} failed.`
      );
      setImportsHistory(await listImportHistory());
      await loadGrid();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import execution failed.");
    }
  }

  return (
    <div style={{ minHeight: "100vh", background: "#0B1220", color: "#F7F9FC" }}>
      <NavBar user={user} />
      <main style={{ maxWidth: 1200, margin: "0 auto", padding: "1.25rem 1rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.75rem", marginBottom: "1rem" }}>
          <div>
            <h1 style={{ fontSize: "1.45rem", fontWeight: 700 }}>
              RoleBridge Data Engineering & Manual Workspace
            </h1>
            <p style={{ color: "#94A3B8", fontSize: "0.88rem" }}>
              Universal CSV &amp; dataset ingestion (10,000+ up to 100,000 rows), spreadsheet-style editing with optimistic locking, ETL quality tracking, and background exports.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {(["grid", "import", "etl", "contracts", "lineage", "integrations"] as TabKey[]).map((k) => (
              <button
                key={k}
                type="button"
                className="ws-surface-hover"
                onClick={() => {
                  setTab(k);
                  setError(null);
                  if (k === "etl") {
                    void getEtlAnalytics().then(setAnalytics).catch(() => {});
                  } else if (k === "contracts") {
                    setContractsLoading(true);
                    void listDataContracts()
                      .then(setContracts)
                      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load contracts."))
                      .finally(() => setContractsLoading(false));
                  } else if (k === "lineage") {
                    setLineageLoading(true);
                    void Promise.all([
                      listDataLineage({ source_id: lineageSourceFilter.trim() || undefined }),
                      getIntegrationObservabilityMetrics(),
                    ])
                      .then(([evs, met]) => {
                        setLineageEvents(evs);
                        setLineageMetrics(met);
                      })
                      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load lineage."))
                      .finally(() => setLineageLoading(false));
                  } else if (k === "integrations") {
                    setIntegrationsLoading(true);
                    void Promise.all([listIntegrationConnections(), listWebhookDeliveries()])
                      .then(([conns, dlvs]) => {
                        setConnections(conns);
                        setWebhookDeliveries(dlvs);
                      })
                      .catch((e) => setError(e instanceof Error ? e.message : "Failed to load integrations."))
                      .finally(() => setIntegrationsLoading(false));
                  }
                }}
                style={{
                  padding: "0.45rem 0.9rem",
                  background: tab === k ? "#2563EB" : "#111C2C",
                  color: "#F8FAFC",
                  border: "1px solid #1E293B",
                  borderRadius: 6,
                  cursor: "pointer",
                  fontSize: "0.88rem",
                }}
              >
                {k === "grid"
                  ? `Workspace Grid (${total.toLocaleString()})`
                  : k === "import"
                    ? "Import Wizard & History"
                    : k === "etl"
                      ? "ETL Analytics"
                      : k === "contracts"
                        ? "Data Contracts"
                        : k === "lineage"
                          ? "Lineage & Quality"
                          : "Integrations & Webhooks"}
              </button>
            ))}
          </div>
        </div>

        {error && (
          <div role="alert" style={{ background: "#3B1219", border: "1px solid #991B1B", color: "#FECACA", padding: "0.65rem 1rem", borderRadius: 6, marginBottom: "0.9rem" }}>
            {error}
          </div>
        )}
        {notice && (
          <div style={{ background: "#0F2942", border: "1px solid #2563EB", color: "#DBEAFE", padding: "0.65rem 1rem", borderRadius: 6, marginBottom: "0.9rem" }}>
            {notice}
          </div>
        )}

        {tab === "grid" && (
          <div style={{ display: "grid", gap: "0.9rem" }}>
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.85rem", borderRadius: 8, display: "flex", flexWrap: "wrap", gap: "0.6rem", alignItems: "center" }}>
              <input
                aria-label="Search workspace records"
                placeholder="Search name, email, title, employer, location..."
                value={search}
                onChange={(e) => {
                  setOffset(0);
                  setSearch(e.target.value);
                }}
                style={{ flex: 1, minWidth: 220, padding: "0.45rem 0.6rem", background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6 }}
              />
              <select
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(e) => {
                  setOffset(0);
                  setStatusFilter(e.target.value);
                }}
                style={{ padding: "0.45rem", background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6 }}
              >
                <option value="">All Statuses</option>
                <option value="ACTIVE">ACTIVE</option>
                <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                <option value="INCOMPLETE">INCOMPLETE</option>
                <option value="CONFLICT">CONFLICT</option>
                <option value="ARCHIVED">ARCHIVED</option>
              </select>
              <button
                type="button"
                onClick={() => setShowNewForm((s) => !s)}
                style={{ padding: "0.45rem 0.85rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 6, cursor: "pointer" }}
              >
                + Add Row
              </button>
              {Object.keys(dirtyEdits).length > 0 && (
                <>
                  <button
                    type="button"
                    onClick={() => void handleSaveDirtyEdits()}
                    style={{ padding: "0.45rem 0.85rem", background: "#166534", color: "#DCFCE7", border: "none", borderRadius: 6, cursor: "pointer" }}
                  >
                    Save {Object.keys(dirtyEdits).length} Unsaved Row(s)
                  </button>
                  <button
                    type="button"
                    onClick={() => setDirtyEdits({})}
                    style={{ padding: "0.45rem 0.7rem", background: "#1E293B", color: "#E2E8F0", border: "1px solid #334155", borderRadius: 6, cursor: "pointer" }}
                  >
                    Undo Edits
                  </button>
                </>
              )}
            </section>

            {/* Column visibility toggles */}
            <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", fontSize: "0.8rem", color: "#94A3B8" }}>
              <span>Columns:</span>
              {Object.keys(visibleCols).map((col) => (
                <label key={col} style={{ display: "flex", gap: 4, alignItems: "center", cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={visibleCols[col]}
                    onChange={(e) => setVisibleCols((prev) => ({ ...prev, [col]: e.target.checked }))}
                  />
                  {col}
                </label>
              ))}
            </div>

            {showNewForm && (
              <form onSubmit={handleCreateRow} style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: "0.55rem" }}>
                <input required placeholder="Full Name*" value={newName} onChange={(e) => setNewName(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Email" value={newEmail} onChange={(e) => setNewEmail(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Current Title" value={newTitle} onChange={(e) => setNewTitle(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Employer" value={newEmployer} onChange={(e) => setNewEmployer(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Location" value={newLocation} onChange={(e) => setNewLocation(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Years Exp" value={newYears} onChange={(e) => setNewYears(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <input placeholder="Skills (comma separated)" value={newSkills} onChange={(e) => setNewSkills(e.target.value)} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }} />
                <button type="submit" style={{ padding: "0.45rem 0.85rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 4, cursor: "pointer" }}>
                  Create Row
                </button>
              </form>
            )}

            {/* Bulk editing & Delete bar */}
            {selectedIds.length > 0 && (
              <section style={{ background: "#17253B", border: "1px solid #2563EB", padding: "0.7rem 0.9rem", borderRadius: 8, display: "flex", flexWrap: "wrap", gap: "0.6rem", alignItems: "center" }}>
                <strong style={{ fontSize: "0.86rem" }}>{selectedIds.length} selected</strong>
                <select value={bulkStatusVal} onChange={(e) => setBulkStatusVal(e.target.value)} style={{ padding: "0.35rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}>
                  <option value="ACTIVE">ACTIVE</option>
                  <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                  <option value="ARCHIVED">ARCHIVED</option>
                </select>
                <button type="button" onClick={() => void handleBulkStatus()} style={{ padding: "0.35rem 0.7rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 4, cursor: "pointer" }}>
                  Apply Status
                </button>
                <input placeholder="Find in Title" value={findText} onChange={(e) => setFindText(e.target.value)} style={{ padding: "0.35rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4, width: 120 }} />
                <input placeholder="Replace" value={replaceText} onChange={(e) => setReplaceText(e.target.value)} style={{ padding: "0.35rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4, width: 120 }} />
                <button type="button" onClick={() => void handleFindReplace()} style={{ padding: "0.35rem 0.7rem", background: "#1E293B", color: "#FFF", border: "1px solid #334155", borderRadius: 4, cursor: "pointer" }}>
                  Find & Replace
                </button>
                <button type="button" onClick={() => void handleBulkDelete(false)} style={{ padding: "0.35rem 0.7rem", background: "#7F1D1D", color: "#FEE2E2", border: "none", borderRadius: 4, cursor: "pointer" }}>
                  Delete Selected
                </button>
                {deletePreviewCount !== null && (
                  <button type="button" onClick={() => void handleBulkDelete(true)} style={{ padding: "0.35rem 0.7rem", background: "#DC2626", color: "#FFF", border: "none", borderRadius: 4, cursor: "pointer" }}>
                    Confirm Delete ({deletePreviewCount} rows)
                  </button>
                )}
              </section>
            )}

            {/* Spreadsheet-style scrollable grid */}
            <div style={{ overflowX: "auto", background: "#111C2C", border: "1px solid #1B2A41", borderRadius: 8 }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
                <thead>
                  <tr style={{ background: "#0F172A", borderBottom: "1px solid #1E293B", textAlign: "left" }}>
                    <th style={{ padding: "0.55rem" }}>
                      <input
                        type="checkbox"
                        checked={records.length > 0 && selectedIds.length === records.length}
                        onChange={(e) => setSelectedIds(e.target.checked ? records.map((r) => r.id) : [])}
                      />
                    </th>
                    <th style={{ padding: "0.55rem", cursor: "pointer" }} onClick={() => { setSortBy("full_name"); setSortDir((d) => (d === "asc" ? "desc" : "asc")); }}>
                      Full Name
                    </th>
                    {visibleCols.email && <th style={{ padding: "0.55rem" }}>Email</th>}
                    {visibleCols.current_title && <th style={{ padding: "0.55rem" }}>Title</th>}
                    {visibleCols.employer && <th style={{ padding: "0.55rem" }}>Employer</th>}
                    {visibleCols.location && <th style={{ padding: "0.55rem" }}>Location</th>}
                    {visibleCols.years_experience && <th style={{ padding: "0.55rem" }}>Years</th>}
                    {visibleCols.skills && <th style={{ padding: "0.55rem" }}>Skills</th>}
                    {visibleCols.record_status && <th style={{ padding: "0.55rem" }}>Status</th>}
                    <th style={{ padding: "0.55rem" }}>Ver</th>
                  </tr>
                </thead>
                <tbody>
                  {records.map((rec) => {
                    const dirty = dirtyEdits[rec.id]?.changes || {};
                    return (
                      <tr key={rec.id} style={{ borderBottom: "1px solid #1E293B", background: dirtyEdits[rec.id] ? "#16243D" : "transparent" }}>
                        <td style={{ padding: "0.45rem 0.55rem" }}>
                          <input
                            type="checkbox"
                            checked={selectedIds.includes(rec.id)}
                            onChange={(e) =>
                              setSelectedIds((prev) =>
                                e.target.checked ? [...prev, rec.id] : prev.filter((x) => x !== rec.id)
                              )
                            }
                          />
                        </td>
                        <td style={{ padding: "0.35rem" }}>
                          <input
                            aria-label={`Edit name ${rec.id}`}
                            value={String(dirty.full_name ?? rec.full_name)}
                            onChange={(e) => queueCellEdit(rec, "full_name", e.target.value)}
                            style={{ width: "100%", minWidth: 140, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                          />
                        </td>
                        {visibleCols.email && (
                          <td style={{ padding: "0.35rem" }}>
                            <input
                              value={String(dirty.email ?? rec.email ?? "")}
                              onChange={(e) => queueCellEdit(rec, "email", e.target.value)}
                              style={{ width: "100%", minWidth: 160, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            />
                          </td>
                        )}
                        {visibleCols.current_title && (
                          <td style={{ padding: "0.35rem" }}>
                            <input
                              value={String(dirty.current_title ?? rec.current_title ?? "")}
                              onChange={(e) => queueCellEdit(rec, "current_title", e.target.value)}
                              style={{ width: "100%", minWidth: 140, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            />
                          </td>
                        )}
                        {visibleCols.employer && (
                          <td style={{ padding: "0.35rem" }}>
                            <input
                              value={String(dirty.employer ?? rec.employer ?? "")}
                              onChange={(e) => queueCellEdit(rec, "employer", e.target.value)}
                              style={{ width: "100%", minWidth: 120, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            />
                          </td>
                        )}
                        {visibleCols.location && (
                          <td style={{ padding: "0.35rem" }}>
                            <input
                              value={String(dirty.location ?? rec.location ?? "")}
                              onChange={(e) => queueCellEdit(rec, "location", e.target.value)}
                              style={{ width: "100%", minWidth: 100, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            />
                          </td>
                        )}
                        {visibleCols.years_experience && (
                          <td style={{ padding: "0.35rem" }}>
                            <input
                              type="number"
                              step="0.5"
                              value={String(dirty.years_experience ?? rec.years_experience ?? "")}
                              onChange={(e) => queueCellEdit(rec, "years_experience", e.target.value ? Number(e.target.value) : null)}
                              style={{ width: 70, padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            />
                          </td>
                        )}
                        {visibleCols.skills && (
                          <td style={{ padding: "0.45rem", maxWidth: 200, color: "#CBD5E1" }}>
                            {rec.skills.join(", ")}
                          </td>
                        )}
                        {visibleCols.record_status && (
                          <td style={{ padding: "0.35rem" }}>
                            <select
                              value={String(dirty.record_status ?? rec.record_status)}
                              onChange={(e) => queueCellEdit(rec, "record_status", e.target.value)}
                              style={{ padding: "0.3rem", background: "#0B1220", color: "#FFF", border: "1px solid #1E293B", borderRadius: 4 }}
                            >
                              <option value="ACTIVE">ACTIVE</option>
                              <option value="NEEDS_REVIEW">NEEDS_REVIEW</option>
                              <option value="INCOMPLETE">INCOMPLETE</option>
                              <option value="CONFLICT">CONFLICT</option>
                              <option value="ARCHIVED">ARCHIVED</option>
                            </select>
                          </td>
                        )}
                        <td style={{ padding: "0.45rem", color: "#94A3B8" }}>v{rec.version}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Pagination */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "0.85rem", color: "#94A3B8" }}>
              <span>
                Showing {records.length === 0 ? 0 : offset + 1}–{offset + records.length} of {total.toLocaleString()}
              </span>
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button
                  type="button"
                  disabled={offset === 0}
                  onClick={() => setOffset((o) => Math.max(0, o - limit))}
                  style={{ padding: "0.35rem 0.75rem", background: "#111C2C", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={offset + limit >= total}
                  onClick={() => setOffset((o) => o + limit)}
                  style={{ padding: "0.35rem 0.75rem", background: "#111C2C", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}
                >
                  Next
                </button>
              </div>
            </div>

            {/* Paste Tabular + Async Export panel */}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: "1rem" }}>
              <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
                <h2 style={{ fontSize: "0.95rem", fontWeight: 600, marginBottom: "0.4rem" }}>Paste Tabular Data (TSV)</h2>
                <textarea
                  rows={3}
                  placeholder={"full_name\temail\tcurrent_title\tskills\nJane Doe\tjane@example.com\tEngineer\tPython, SQL"}
                  value={pasteText}
                  onChange={(e) => setPasteText(e.target.value)}
                  style={{ width: "100%", padding: "0.45rem", background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 4, fontSize: "0.8rem" }}
                />
                <button type="button" onClick={() => void handlePasteRows()} style={{ marginTop: "0.5rem", padding: "0.4rem 0.85rem", background: "#1E293B", color: "#FFF", border: "1px solid #334155", borderRadius: 4, cursor: "pointer" }}>
                  Import Pasted Rows
                </button>
              </section>

              <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
                <h2 style={{ fontSize: "0.95rem", fontWeight: 600, marginBottom: "0.4rem" }}>Export Filtered / Selected Data</h2>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap", marginBottom: "0.5rem" }}>
                  <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value as "csv" | "xlsx" | "json" | "jsonl")} style={{ padding: "0.35rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}>
                    <option value="csv">CSV</option>
                    <option value="xlsx">XLSX</option>
                    <option value="json">JSON</option>
                    <option value="jsonl">JSONL</option>
                  </select>
                  <label style={{ fontSize: "0.8rem", display: "flex", gap: 4, alignItems: "center" }}>
                    <input type="checkbox" checked={includeSensitive} onChange={(e) => setIncludeSensitive(e.target.checked)} />
                    Include emails & confidence
                  </label>
                  <button type="button" onClick={() => void handleExport()} style={{ padding: "0.4rem 0.85rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 4, cursor: "pointer" }}>
                    Generate Export
                  </button>
                </div>
                {exportsList.slice(0, 3).map((ex) => (
                  <div key={ex.id} style={{ fontSize: "0.8rem", display: "flex", justifyContent: "space-between", padding: "0.2rem 0" }}>
                    <span>{ex.export_format.toUpperCase()} ({ex.row_count} rows · {ex.status})</span>
                    {ex.status === "COMPLETED" && (
                      <a href={`${API_BASE}/workspace/exports/${ex.id}/download`} style={{ color: "#60A5FA" }}>
                        Download
                      </a>
                    )}
                  </div>
                ))}
              </section>
            </div>
          </div>
        )}

        {tab === "import" && (
          <div style={{ display: "grid", gap: "1rem" }}>
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Universal File Import Wizard (CSV, TSV, XLSX, XLS, JSON, JSONL, PDF, DOCX)
              </h2>
              <p style={{ margin: "0 0 0.75rem 0", fontSize: "0.82rem", color: "#94A3B8" }}>
                Supports CSV and structured files of 10,000+ rows (up to 100,000 rows max per upload) as well as PDF and DOCX documents.
              </p>
              <form onSubmit={handlePreviewUpload} style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", alignItems: "center" }}>
                <input
                  type="file"
                  accept=".csv,.tsv,.xlsx,.xls,.json,.jsonl,.ndjson,.pdf,.docx"
                  onChange={(e) => setImportFile(e.target.files?.[0] || null)}
                />
                <button type="submit" disabled={!importFile} style={{ padding: "0.45rem 0.9rem", background: "#2563EB", color: "#FFF", border: "none", borderRadius: 6, cursor: "pointer" }}>
                  Upload & Preview Structure
                </button>
              </form>

              {preview && (
                <div style={{ marginTop: "1rem", display: "grid", gap: "0.75rem" }}>
                  <div style={{ fontSize: "0.85rem", color: "#CBD5E1" }}>
                    Format: <strong>{preview.file_format.toUpperCase()}</strong> • Encoding: {preview.detected_encoding || "binary"} • Estimated rows: <strong>{preview.estimated_total_rows.toLocaleString()}</strong>
                  </div>

                  {preview.available_sheets.length > 1 && (
                    <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                      <span style={{ fontSize: "0.85rem" }}>Sheet:</span>
                      <select
                        value={preview.sheet_name || ""}
                        onChange={(e) => void switchImportSheet(preview.id, e.target.value).then((res) => { setPreview(res); setMapping(res.suggested_mapping); })}
                        style={{ padding: "0.35rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}
                      >
                        {preview.available_sheets.map((s) => (
                          <option key={s} value={s}>{s}</option>
                        ))}
                      </select>
                    </div>
                  )}

                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.5rem" }}>
                    {preview.headers.map((h) => (
                      <div key={h} style={{ background: "#0B1220", padding: "0.45rem", borderRadius: 4, border: "1px solid #1E293B", fontSize: "0.8rem" }}>
                        <div style={{ color: "#94A3B8" }}>{h}</div>
                        <select
                          value={mapping[h] || ""}
                          onChange={(e) => setMapping((prev) => ({ ...prev, [h]: e.target.value }))}
                          style={{ width: "100%", marginTop: 4, padding: "0.25rem", background: "#111C2C", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}
                        >
                          {CANONICAL_TARGETS.map((t) => (
                            <option key={t} value={t}>{t || "(Ignore column)"}</option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>

                  <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", alignItems: "center" }}>
                    <select value={importMode} onChange={(e) => setImportMode(e.target.value as "upsert" | "insert_only" | "update_only")} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}>
                      <option value="upsert">Upsert (Insert new + Update existing)</option>
                      <option value="insert_only">Insert Only (Skip duplicates)</option>
                      <option value="update_only">Update Only</option>
                    </select>
                    <select value={uniqueKey} onChange={(e) => setUniqueKey(e.target.value as "external_key" | "email")} style={{ padding: "0.4rem", background: "#0B1220", color: "#FFF", border: "1px solid #334155", borderRadius: 4 }}>
                      <option value="external_key">Match Unique Key: external_key</option>
                      <option value="email">Match Unique Key: email</option>
                    </select>
                    <button
                      type="button"
                      onClick={() => void validateImportDataset(preview.id, { mapping, import_mode: importMode, unique_key: uniqueKey }).then(setValidationResult)}
                      style={{ padding: "0.45rem 0.85rem", background: "#1E293B", color: "#FFF", border: "1px solid #334155", borderRadius: 6, cursor: "pointer" }}
                    >
                      Validate Sample
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleExecuteImport()}
                      style={{ padding: "0.45rem 0.95rem", background: "#166534", color: "#DCFCE7", border: "none", borderRadius: 6, cursor: "pointer" }}
                    >
                      Execute Import
                    </button>
                  </div>

                  {validationResult && (
                    <div style={{ fontSize: "0.84rem", background: "#0B1220", padding: "0.6rem", borderRadius: 6 }}>
                      Checked {validationResult.total_checked} rows: {validationResult.valid_rows} valid, {validationResult.invalid_rows} invalid, {validationResult.duplicate_rows} duplicate(s).
                    </div>
                  )}
                </div>
              )}
            </section>

            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.6rem" }}>Import History & Rejection Reports</h2>
              {importsHistory.map((imp) => (
                <div key={imp.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.7rem", borderRadius: 6, marginBottom: "0.55rem", fontSize: "0.84rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                    <strong>{imp.original_filename} ({imp.file_format.toUpperCase()} · {imp.status})</strong>
                    <div style={{ display: "flex", gap: "0.5rem" }}>
                      {(imp.status === "QUEUED" || imp.status === "RUNNING") && (
                        <button type="button" onClick={() => void cancelImportRun(imp.id).then(() => listImportHistory().then(setImportsHistory))} style={{ color: "#FCA5A5", background: "transparent", border: "none", cursor: "pointer" }}>
                          Cancel
                        </button>
                      )}
                      {imp.failed_rows > 0 && (
                        <>
                          <button type="button" onClick={() => { setInspectedImportId(imp.id); void listImportFailedRows(imp.id).then(setFailedRows); }} style={{ color: "#60A5FA", background: "transparent", border: "none", cursor: "pointer" }}>
                            Inspect Failures
                          </button>
                          <a href={`${API_BASE}/imports/${imp.id}/rejection-report?fmt=csv`} style={{ color: "#93C5FD" }}>
                            Rejection CSV
                          </a>
                          <button type="button" onClick={() => void retryImportFailures(imp.id).then(() => listImportHistory().then(setImportsHistory))} style={{ color: "#86EFAC", background: "transparent", border: "none", cursor: "pointer" }}>
                            Retry Failures
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                  <div style={{ color: "#94A3B8", marginTop: 4 }}>
                    Total: {imp.total_rows.toLocaleString()} • Inserted: {imp.inserted_rows.toLocaleString()} • Updated: {imp.updated_rows.toLocaleString()} • Failed: {imp.failed_rows.toLocaleString()} • Duplicates: {imp.duplicate_rows.toLocaleString()}
                    {imp.processing_duration_ms !== null && ` • Duration: ${imp.processing_duration_ms} ms`}
                  </div>
                </div>
              ))}
              {inspectedImportId && failedRows.length > 0 && (
                <div style={{ marginTop: "0.75rem", background: "#1A1320", padding: "0.7rem", borderRadius: 6, fontSize: "0.8rem" }}>
                  <strong>Failed/Skipped Rows ({failedRows.length})</strong>
                  {failedRows.slice(0, 10).map((r) => (
                    <div key={r.id} style={{ marginTop: 4 }}>
                      Row {r.row_number} [{r.outcome}]: {r.errors.map((e) => e.message).join("; ")}
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}

        {tab === "etl" && analytics && (
          <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "0.85rem" }}>
            <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
              <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Workspace Records</div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{analytics.total_talent_records.toLocaleString()}</div>
              <div style={{ fontSize: "0.78rem", color: "#CBD5E1" }}>Active: {analytics.active_records} • Incomplete: {analytics.incomplete_records}</div>
            </div>
            <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
              <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Data Completeness & Confidence</div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{Math.round(analytics.avg_completeness_score * 100)}%</div>
              <div style={{ fontSize: "0.78rem", color: "#CBD5E1" }}>Avg Confidence: {analytics.avg_extraction_confidence}</div>
            </div>
            <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
              <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Ingestion Runs</div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{analytics.completed_imports} / {analytics.total_imports}</div>
              <div style={{ fontSize: "0.78rem", color: "#CBD5E1" }}>Avg Duration: {analytics.avg_import_duration_ms} ms</div>
            </div>
            <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
              <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Talent Graph & Search Sync</div>
              <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{analytics.talent_graph_edges.toLocaleString()} edges</div>
              <div style={{ fontSize: "0.78rem", color: "#CBD5E1" }}>Nodes: {analytics.talent_graph_nodes.toLocaleString()} • Search Docs: {analytics.search_documents_count}</div>
            </div>
          </section>
        )}

        {tab === "contracts" && (
          <div style={{ display: "grid", gap: "1rem" }}>
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.65rem" }}>
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600 }}>Versioned Entity Data Contracts</h2>
                {contractsLoading && <span style={{ color: "#93C5FD", fontSize: "0.82rem" }}>Loading contracts...</span>}
              </div>
              {contracts.length === 0 && !contractsLoading ? (
                <p style={{ color: "#94A3B8", fontSize: "0.86rem" }}>No data contracts available.</p>
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: "0.7rem" }}>
                  {contracts.map((c) => {
                    const fieldNames = Object.keys(c.schema_json?.fields || {});
                    return (
                      <div key={c.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.75rem", borderRadius: 6, fontSize: "0.83rem" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                          <strong style={{ color: "#F8FAFC", textTransform: "uppercase" }}>{c.entity_type} v{c.version}</strong>
                          <span style={{ color: "#93C5FD" }}>{c.compatibility_mode} · {c.status}</span>
                        </div>
                        <p style={{ color: "#94A3B8", marginBottom: 4 }}>{c.description || "Canonical schema contract"}</p>
                        <div style={{ color: "#CBD5E1", fontSize: "0.78rem" }}>
                          Fields ({fieldNames.length}): {fieldNames.join(", ")}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.6rem" }}>Contract Compatibility Check & Record Validator</h2>
              <div style={{ display: "grid", gap: "0.75rem" }}>
                <div style={{ display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
                  <select
                    aria-label="Contract Entity Type"
                    value={contractEntity}
                    onChange={(e) => setContractEntity(e.target.value as ContractEntityType)}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.45rem 0.6rem" }}
                  >
                    {(["candidate", "job", "application", "skill", "credential", "evidence"] as ContractEntityType[]).map((et) => (
                      <option key={et} value={et}>{et}</option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={async () => {
                      setError(null);
                      setNotice(null);
                      try {
                        const parsed = JSON.parse(contractSampleJson);
                        const records = Array.isArray(parsed) ? parsed : [parsed];
                        const res = await validateRecordsAgainstContract({ entity_type: contractEntity, records });
                        setContractValidation(res);
                      } catch (err) {
                        setError(err instanceof Error ? err.message : "Invalid JSON payload or validation failed.");
                      }
                    }}
                    style={{ padding: "0.45rem 0.9rem", background: "#2563EB", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.86rem" }}
                  >
                    Validate JSON Against Contract
                  </button>
                </div>
                <textarea
                  aria-label="Contract Sample Records JSON"
                  rows={3}
                  value={contractSampleJson}
                  onChange={(e) => setContractSampleJson(e.target.value)}
                  style={{ width: "100%", background: "#0B1220", color: "#E2E8F0", border: "1px solid #334155", borderRadius: 6, padding: "0.55rem", fontFamily: "monospace", fontSize: "0.82rem" }}
                />
                {contractValidation && (
                  <div style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.65rem", borderRadius: 6, fontSize: "0.83rem" }}>
                    <strong>
                      {contractValidation.entity_type} v{contractValidation.contract_version}: {contractValidation.valid_count} valid, {contractValidation.invalid_count} invalid
                    </strong>
                    {contractValidation.issues.map((iss, idx) => (
                      <div key={idx} style={{ color: "#FCA5A5", marginTop: 4 }}>
                        Row {iss.row_index} · {iss.field} [{iss.code}]: {iss.message}
                      </div>
                    ))}
                  </div>
                )}

                <div style={{ borderTop: "1px solid #1E293B", paddingTop: "0.75rem", display: "flex", gap: "0.6rem", flexWrap: "wrap", alignItems: "center" }}>
                  <input
                    aria-label="New Contract Field Name"
                    value={compatFieldName}
                    onChange={(e) => setCompatFieldName(e.target.value)}
                    placeholder="New field name"
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                  />
                  <label style={{ fontSize: "0.83rem", color: "#CBD5E1", display: "flex", alignItems: "center", gap: 4 }}>
                    <input type="checkbox" checked={compatFieldRequired} onChange={(e) => setCompatFieldRequired(e.target.checked)} />
                    Required (Breaking under BACKWARD)
                  </label>
                  <select
                    aria-label="Compatibility Mode"
                    value={compatMode}
                    onChange={(e) => setCompatMode(e.target.value as "BACKWARD" | "STRICT")}
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                  >
                    <option value="BACKWARD">BACKWARD</option>
                    <option value="STRICT">STRICT</option>
                  </select>
                  <button
                    type="button"
                    onClick={async () => {
                      setError(null);
                      const latest = contracts.filter((c) => c.entity_type === contractEntity).sort((a, b) => b.version - a.version)[0];
                      const baseFields = { ...(latest?.schema_json?.fields || {}) };
                      if (compatFieldName.trim()) {
                        baseFields[compatFieldName.trim()] = {
                          field_type: "string",
                          required: compatFieldRequired,
                          nullable: !compatFieldRequired,
                          unique: false,
                        };
                      }
                      try {
                        const res = await checkContractCompatibility({
                          entity_type: contractEntity,
                          compatibility_mode: compatMode,
                          fields: baseFields,
                        });
                        setCompatResult(res);
                      } catch (err) {
                        setError(err instanceof Error ? err.message : "Compatibility check failed.");
                      }
                    }}
                    style={{ padding: "0.45rem 0.85rem", background: "#1E293B", color: "#E2E8F0", border: "1px solid #334155", borderRadius: 6, cursor: "pointer", fontSize: "0.84rem" }}
                  >
                    Check Compatibility
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      setError(null);
                      setNotice(null);
                      const latest = contracts.filter((c) => c.entity_type === contractEntity).sort((a, b) => b.version - a.version)[0];
                      const baseFields = { ...(latest?.schema_json?.fields || {}) };
                      if (compatFieldName.trim()) {
                        baseFields[compatFieldName.trim()] = {
                          field_type: "string",
                          required: compatFieldRequired,
                          nullable: !compatFieldRequired,
                          unique: false,
                        };
                      }
                      try {
                        const created = await publishContractVersion({
                          entity_type: contractEntity,
                          compatibility_mode: compatMode,
                          description: `Added field '${compatFieldName.trim()}'`,
                          fields: baseFields,
                        });
                        setNotice(`Published ${created.entity_type} contract v${created.version}.`);
                        setContracts(await listDataContracts());
                      } catch (err) {
                        setError(err instanceof Error ? err.message : "Contract publish rejected.");
                      }
                    }}
                    style={{ padding: "0.45rem 0.85rem", background: "#0F766E", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.84rem" }}
                  >
                    Publish Contract Version
                  </button>
                </div>
                {compatResult && (
                  <div style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.65rem", borderRadius: 6, fontSize: "0.83rem" }}>
                    <strong style={{ color: compatResult.compatible ? "#86EFAC" : "#FCA5A5" }}>
                      {compatResult.compatible ? "Compatible evolution" : "Incompatible (Breaking Change Detected)"}
                    </strong>
                    {compatResult.breaking_changes.map((b, i) => (
                      <div key={i} style={{ color: "#FCA5A5", marginTop: 3 }}>Breaking: {b}</div>
                    ))}
                    {compatResult.non_breaking_changes.map((nb, i) => (
                      <div key={i} style={{ color: "#86EFAC", marginTop: 3 }}>Non-breaking: {nb}</div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>
        )}

        {tab === "lineage" && (
          <div style={{ display: "grid", gap: "1rem" }}>
            {lineageMetrics && (
              <section style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "0.85rem" }}>
                <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
                  <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Total Import Runs</div>
                  <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{lineageMetrics.total_imports.toLocaleString()}</div>
                </div>
                <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
                  <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Active Talent Records</div>
                  <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{lineageMetrics.active_talent_records.toLocaleString()}</div>
                </div>
                <div style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "0.9rem", borderRadius: 8 }}>
                  <div style={{ color: "#94A3B8", fontSize: "0.8rem" }}>Lineage Audit Events</div>
                  <div style={{ fontSize: "1.35rem", fontWeight: 700 }}>{lineageMetrics.lineage_events_count.toLocaleString()}</div>
                </div>
              </section>
            )}
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.75rem" }}>
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600 }}>End-to-End Pipeline Lineage Events</h2>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  <input
                    aria-label="Filter Lineage Source ID"
                    value={lineageSourceFilter}
                    onChange={(e) => setLineageSourceFilter(e.target.value)}
                    placeholder="Filter by source_id..."
                    style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.35rem 0.6rem", fontSize: "0.84rem" }}
                  />
                  <button
                    type="button"
                    onClick={() => {
                      setLineageLoading(true);
                      void listDataLineage({ source_id: lineageSourceFilter.trim() || undefined })
                        .then(setLineageEvents)
                        .finally(() => setLineageLoading(false));
                    }}
                    style={{ padding: "0.35rem 0.8rem", background: "#2563EB", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.84rem" }}
                  >
                    Refresh
                  </button>
                </div>
              </div>
              {lineageLoading ? (
                <p style={{ color: "#93C5FD", fontSize: "0.85rem" }}>Loading lineage events...</p>
              ) : lineageEvents.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.85rem" }}>No lineage events recorded yet.</p>
              ) : (
                <div style={{ display: "grid", gap: "0.45rem" }}>
                  {lineageEvents.map((ev) => (
                    <div key={ev.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.65rem", borderRadius: 6, fontSize: "0.82rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                        <strong>
                          {ev.source_type}:{ev.source_id} → [{ev.transformation_stage}] → {ev.target_type}:{ev.target_id}
                        </strong>
                        <span style={{ color: ev.status === "SUCCEEDED" ? "#86EFAC" : "#FCA5A5" }}>
                          {ev.status}{ev.contract_entity ? ` · ${ev.contract_entity} v${ev.contract_version ?? "?"}` : ""}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}

        {tab === "integrations" && (
          <div style={{ display: "grid", gap: "1rem" }}>
            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.6rem" }}>Configure Integration Connection (Secret Env-Var Reference Only)</h2>
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "0.55rem", marginBottom: "0.7rem" }}>
                <input
                  aria-label="Provider Key"
                  value={connProviderKey}
                  onChange={(e) => setConnProviderKey(e.target.value)}
                  placeholder="provider_key (e.g. greenhouse_ats)"
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                />
                <input
                  aria-label="Display Name"
                  value={connDisplayName}
                  onChange={(e) => setConnDisplayName(e.target.value)}
                  placeholder="Display Name"
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                />
                <select
                  aria-label="Adapter Type"
                  value={connAdapterType}
                  onChange={(e) => setConnAdapterType(e.target.value as typeof connAdapterType)}
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                >
                  <option value="webhook_inbound">webhook_inbound</option>
                  <option value="ats_rest">ats_rest</option>
                  <option value="webhook_outbound">webhook_outbound</option>
                  <option value="storage">storage</option>
                  <option value="registry">registry</option>
                </select>
                <select
                  aria-label="Auth Mode"
                  value={connAuthMode}
                  onChange={(e) => setConnAuthMode(e.target.value as typeof connAuthMode)}
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                >
                  <option value="hmac_webhook">hmac_webhook</option>
                  <option value="bearer_env">bearer_env</option>
                  <option value="api_key_env">api_key_env</option>
                  <option value="none">none</option>
                </select>
                <input
                  aria-label="Secret Env Var Name"
                  value={connSecretEnvVar}
                  onChange={(e) => setConnSecretEnvVar(e.target.value)}
                  placeholder="SECRET_ENV_VAR_NAME"
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                />
                <input
                  aria-label="Endpoint URL"
                  value={connEndpointUrl}
                  onChange={(e) => setConnEndpointUrl(e.target.value)}
                  placeholder="https://api.example.com (optional)"
                  style={{ background: "#0B1220", color: "#F8FAFC", border: "1px solid #334155", borderRadius: 6, padding: "0.42rem 0.6rem" }}
                />
              </div>
              <div style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                <label style={{ fontSize: "0.84rem", color: "#CBD5E1", display: "flex", alignItems: "center", gap: 5 }}>
                  <input type="checkbox" checked={connEnabled} onChange={(e) => setConnEnabled(e.target.checked)} />
                  Enabled
                </label>
                <button
                  type="button"
                  onClick={async () => {
                    setError(null);
                    setNotice(null);
                    try {
                      const saved = await upsertIntegrationConnection({
                        provider_key: connProviderKey.trim(),
                        adapter_type: connAdapterType,
                        display_name: connDisplayName.trim(),
                        endpoint_url: connEndpointUrl.trim() || null,
                        auth_mode: connAuthMode,
                        secret_env_var: connSecretEnvVar.trim() || null,
                        is_enabled: connEnabled,
                      });
                      setNotice(`Saved integration connection '${saved.provider_key}' (${saved.last_status}).`);
                      setConnections(await listIntegrationConnections());
                    } catch (err) {
                      setError(err instanceof Error ? err.message : "Failed to save integration connection.");
                    }
                  }}
                  style={{ padding: "0.45rem 0.9rem", background: "#2563EB", color: "#FFFFFF", border: "none", borderRadius: 6, cursor: "pointer", fontSize: "0.86rem" }}
                >
                  Save Connection
                </button>
              </div>
            </section>

            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", marginBottom: "0.6rem" }}>
                <h2 style={{ fontSize: "1.05rem", fontWeight: 600 }}>Configured Connectors ({connections.length})</h2>
                {integrationsLoading && <span style={{ color: "#93C5FD", fontSize: "0.82rem" }}>Refreshing...</span>}
              </div>
              {connections.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.85rem" }}>No integration connectors configured.</p>
              ) : (
                <div style={{ display: "grid", gap: "0.55rem" }}>
                  {connections.map((c) => (
                    <div key={c.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.7rem", borderRadius: 6, fontSize: "0.83rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                        <strong>{c.display_name} ({c.provider_key} · {c.adapter_type})</strong>
                        <div style={{ display: "flex", gap: "0.6rem", alignItems: "center" }}>
                          <span style={{ color: c.secret_configured ? "#86EFAC" : "#FCD34D" }}>
                            {c.last_status} · Secret: {c.secret_configured ? "Configured" : `Missing (${c.secret_env_var || "none"})`}
                          </span>
                          <button
                            type="button"
                            onClick={async () => {
                              setError(null);
                              setNotice(null);
                              try {
                                const res = await syncIntegrationConnection(c.provider_key);
                                setNotice(`Sync status for '${c.provider_key}': ${String(res.status || "checked")}`);
                                setConnections(await listIntegrationConnections());
                              } catch (err) {
                                setError(err instanceof Error ? err.message : "Sync check failed.");
                              }
                            }}
                            style={{ padding: "0.25rem 0.6rem", background: "#1E293B", color: "#93C5FD", border: "1px solid #334155", borderRadius: 4, cursor: "pointer" }}
                          >
                            Test / Sync
                          </button>
                          {user?.roles?.includes("ADMIN") && (
                            <button
                              type="button"
                              onClick={async () => {
                                setError(null);
                                try {
                                  await deleteIntegrationConnection(c.provider_key);
                                  setConnections(await listIntegrationConnections());
                                } catch (err) {
                                  setError(err instanceof Error ? err.message : "Delete failed.");
                                }
                              }}
                              style={{ padding: "0.25rem 0.6rem", background: "#3B1219", color: "#FCA5A5", border: "1px solid #991B1B", borderRadius: 4, cursor: "pointer" }}
                            >
                              Delete
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>

            <section style={{ background: "#111C2C", border: "1px solid #1B2A41", padding: "1rem", borderRadius: 8 }}>
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.45rem" }}>Inbound Signed Webhook Deliveries ({webhookDeliveries.length})</h2>
              <p style={{ color: "#94A3B8", fontSize: "0.8rem", marginBottom: "0.65rem" }}>
                Endpoint: <code>POST {API_BASE}/integrations/webhooks/&lt;provider_key&gt;</code> using headers <code>X-RoleBridge-Signature</code> (HMAC-SHA256), <code>X-RoleBridge-Timestamp</code> (300s replay window), and <code>X-RoleBridge-Delivery-Id</code>.
              </p>
              {webhookDeliveries.length === 0 ? (
                <p style={{ color: "#94A3B8", fontSize: "0.85rem" }}>No webhook deliveries recorded yet.</p>
              ) : (
                <div style={{ display: "grid", gap: "0.45rem" }}>
                  {webhookDeliveries.map((d) => (
                    <div key={d.id} style={{ background: "#0B1220", border: "1px solid #1E293B", padding: "0.6rem", borderRadius: 6, fontSize: "0.82rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                        <strong>{d.provider_key} · {d.event_type} · {d.delivery_id}</strong>
                        <span style={{ color: d.signature_valid ? "#86EFAC" : "#FCA5A5" }}>
                          {d.status} · Records: {d.records_affected}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
