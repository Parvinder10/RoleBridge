"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { NavBar } from "@/components/NavBar";
import {
  API_BASE,
  ApiError,
  DataExportItem,
  DataImportItem,
  DataImportRowItem,
  EtlAnalytics,
  ImportPreview,
  TalentRecordItem,
  User,
  apiFetch,
  bulkDeleteWorkspaceRecords,
  bulkUpdateWorkspaceRecords,
  cancelImportRun,
  createWorkspaceRecord,
  executeImportDataset,
  getEtlAnalytics,
  listImportFailedRows,
  listImportHistory,
  listWorkspaceExports,
  listWorkspaceRecords,
  pasteWorkspaceRows,
  requestWorkspaceExport,
  retryImportFailures,
  switchImportSheet,
  uploadImportPreview,
  validateImportDataset,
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

type TabKey = "grid" | "import" | "etl";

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
              Universal dataset ingestion (up to 100,000 rows), spreadsheet-style editing with optimistic locking, ETL quality tracking, and background exports.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            {(["grid", "import", "etl"] as TabKey[]).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => {
                  setTab(k);
                  if (k === "etl") {
                    void getEtlAnalytics().then(setAnalytics).catch(() => {});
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
                    : "ETL Analytics"}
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
              <h2 style={{ fontSize: "1.05rem", fontWeight: 600, marginBottom: "0.5rem" }}>
                Universal File Import Wizard (CSV, TSV, XLSX, XLS, JSON, JSONL, PDF, DOCX)
              </h2>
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
      </main>
    </div>
  );
}
