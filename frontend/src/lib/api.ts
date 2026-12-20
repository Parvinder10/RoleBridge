export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api/v1";

export interface User {
  id: string;
  email: string;
  roles: string[];
  is_active: boolean;
  created_at: string;
  candidate_id: string | null;
  csrf_token?: string | null;
}

export interface JobRequirement {
  id?: string;
  skill_id?: string | null;
  requirement_type: "skill" | "experience" | "education" | "certification" | "work_auth";
  priority: "required" | "preferred";
  label: string;
  min_years?: number | null;
  specification?: Record<string, unknown>;
}

export interface JobVersion {
  id: string;
  job_id: string;
  version_number: number;
  title: string;
  department: string | null;
  location: string | null;
  description_text: string;
  is_published: boolean;
  created_by: string;
  updated_by: string | null;
  published_by: string | null;
  created_at: string;
  updated_at: string;
  published_at: string | null;
  requirements: JobRequirement[];
}

export interface Job {
  id: string;
  created_by: string;
  status: string;
  created_at: string;
  latest_version: JobVersion | null;
  published_version: JobVersion | null;
}

export interface SkillTaxonomyItem {
  id: string;
  canonical_name: string;
  category: string;
  onet_element_id: string | null;
  source_dataset: string;
  source_version: string;
}

export interface ResumeItem {
  id: string;
  candidate_id: string;
  original_filename: string;
  detected_file_type: string;
  file_size_bytes: number;
  sha256_checksum: string;
  status: string;
  is_active: boolean;
  failure_reason_code: string | null;
  created_at: string;
  updated_at: string;
}

export interface ResumeExtraction {
  id: string;
  resume_id: string;
  candidate_id: string;
  extraction_version: number;
  status: string;
  extractor_name: string;
  extractor_version: string;
  extraction_method?: string;
  confidence?: number | null;
  quality_flags_json?: string[];
  diagnostics_json?: Record<string, unknown>;
  page_count: number | null;
  block_count: number;
  error_code: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface EvidenceCorrection {
  id: string;
  evidence_block_id: string;
  corrected_text: string;
  reason: string | null;
  created_at: string;
}

export interface EvidenceBlock {
  id: string;
  extraction_id: string;
  block_index: number;
  block_type: string;
  page_number: number | null;
  extraction_method?: string;
  confidence?: number | null;
  section_hint?: string | null;
  raw_text: string;
  char_start: number;
  char_end: number;
  created_at: string;
  latest_correction: EvidenceCorrection | null;
}

export interface ResumeEvidenceResponse {
  resume_id: string;
  extraction: ResumeExtraction | null;
  blocks: EvidenceBlock[];
}

export interface ProfileExtraction {
  id: string;
  candidate_id: string;
  resume_id: string;
  resume_extraction_id: string;
  profile_version: number;
  status: string;
  extractor_name: string;
  extractor_version: string;
  taxonomy_version: string;
  items_extracted: number;
  quality_flags_json?: string[];
  diagnostics_json?: Record<string, unknown>;
  error_code: string | null;
  created_at: string;
}

export interface CandidateCredentialItem {
  id: string;
  candidate_id: string;
  resume_id: string | null;
  profile_extraction_id: string | null;
  profile_entry_id: string | null;
  evidence_block_id: string | null;
  credential_type: string;
  title: string;
  issuer: string | null;
  credential_identifier: string | null;
  issue_date_text: string | null;
  expiry_date_text: string | null;
  parsed_issue_date: string | null;
  parsed_expiry_date: string | null;
  status: string;
  verification_method: string;
  issuer_reference: string | null;
  source_snippet: string | null;
  evidence_purged: boolean;
  confidence: number | null;
  flags_json: string[];
  reviewer_id: string | null;
  reviewed_at: string | null;
  decision_rationale: string | null;
  review_version: number;
  consent_recorded: boolean;
  consent_recorded_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CredentialVerificationEventItem {
  id: string;
  credential_id: string;
  actor_id: string | null;
  actor_role: string;
  action: string;
  previous_status: string | null;
  new_status: string;
  verification_method: string | null;
  issuer_reference: string | null;
  rationale: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface CredentialDetailResponse {
  credential: CandidateCredentialItem;
  events: CredentialVerificationEventItem[];
}

export interface ExternalVerificationCheckResponse {
  provider_name: string;
  available: boolean;
  status: string;
  detail: string;
}

export interface TalentWorkflowItem {
  id: string;
  workflow_type: string;
  definition_version: string;
  job_id: string;
  job_version_id: string;
  created_by: string;
  title: string;
  status: string;
  current_step: string;
  step_order_json: string[];
  config_json: Record<string, unknown>;
  requirement_interpretation_json: Record<string, unknown>;
  shortlist_json: {
    items?: Array<{
      candidate_id: string;
      search_rank?: number;
      eligibility_status?: string;
      missing_requirements?: string[];
      cited_evidence_ids?: string[];
      summary?: string;
    }>;
  };
  interview_plan_json: {
    job_title?: string;
    rubric_principle?: string;
    candidate_plans?: Array<{
      candidate_id: string;
      focus_skills?: string[];
      evidence_gap_questions?: string[];
    }>;
  };
  idempotency_key: string | null;
  retry_count: number;
  max_retries: number;
  version: number;
  last_error: string | null;
  correlation_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface WorkflowStepItem {
  id: string;
  workflow_id: string;
  step_name: string;
  step_index: number;
  status: string;
  attempt: number;
  latency_ms: number | null;
  error_message: string | null;
  output_json: Record<string, unknown>;
  evidence_refs_json: Array<Record<string, unknown>>;
}

export interface WorkflowApprovalItem {
  id: string;
  workflow_id: string;
  action_type: string;
  status: string;
  reviewer_role: string | null;
  rationale: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface McpToolInvocationItem {
  id: string;
  correlation_id: string;
  actor_role: string;
  tool_name: string;
  is_write_tool: boolean;
  status: string;
  error_code: string | null;
  latency_ms: number;
  created_at: string;
}

export interface TalentWorkflowDetailResponse {
  workflow: TalentWorkflowItem;
  steps: WorkflowStepItem[];
  approvals: WorkflowApprovalItem[];
  recent_tool_invocations: McpToolInvocationItem[];
}

export interface McpStatusResponse {
  protocol_version: string;
  sdk_name: string;
  sdk_version: string;
  transports: string[];
  tools: Array<{
    name: string;
    description: string;
    is_write_tool: boolean;
    requires_human_approval: boolean;
    allowed_roles: string[];
  }>;
  recent_invocations: McpToolInvocationItem[];
}

export interface CandidateSkillItem {
  id: string;
  candidate_id: string;
  profile_extraction_id: string;
  resume_id: string;
  evidence_block_id: string;
  skill_taxonomy_id: string | null;
  original_text: string;
  normalized_name: string;
  source_snippet: string;
  evidence_type: string;
  review_status: string;
  created_at: string;
  updated_at: string;
}

export interface CandidateProfileEntryItem {
  id: string;
  candidate_id: string;
  profile_extraction_id: string;
  resume_id: string;
  evidence_block_id: string;
  entry_type: string;
  title: string | null;
  organization: string | null;
  start_date_text: string | null;
  end_date_text: string | null;
  description: string | null;
  source_snippet: string;
  evidence_type: string;
  review_status: string;
  created_at: string;
  updated_at: string;
}

export interface StructuredProfile {
  candidate_id: string;
  latest_extraction: ProfileExtraction | null;
  skills: CandidateSkillItem[];
  education: CandidateProfileEntryItem[];
  experience: CandidateProfileEntryItem[];
  projects: CandidateProfileEntryItem[];
  certifications: CandidateProfileEntryItem[];
}

export interface ProfileFieldCorrection {
  id: string;
  target_type: string;
  target_id: string;
  action: string;
  previous_values: Record<string, unknown>;
  corrected_values: Record<string, unknown>;
  reason: string | null;
  created_at: string;
}

export interface ProfileItemEvidence {
  target_type: "skill" | "entry";
  target_id: string;
  source_snippet: string;
  evidence_block_id: string;
  resume_id: string;
  block_type: string;
  page_number: number | null;
  block_raw_text: string;
  correction_history: ProfileFieldCorrection[];
}

export interface MatchedSkillSummary {
  id: string;
  original_text: string;
  normalized_name: string;
  evidence_type: string;
  review_status: string;
  evidence_block_id: string;
  source_snippet: string;
}

export interface RelevantEntrySummary {
  id: string;
  entry_type: string;
  title: string | null;
  organization: string | null;
  start_date_text: string | null;
  end_date_text: string | null;
  review_status: string;
  evidence_block_id: string;
  source_snippet: string;
}

export interface SearchEvidenceRef {
  target_type: "skill" | "entry";
  target_id: string;
  evidence_block_id: string;
  resume_id: string;
  source_snippet: string;
  review_status: string;
  evidence_type: string;
}

export interface CandidateSearchResult {
  rank: number;
  candidate_id: string;
  full_name: string;
  resume_id: string;
  profile_extraction_id: string;
  lexical_score: number | null;
  lexical_rank: number | null;
  semantic_score: number | null;
  semantic_rank: number | null;
  rrf_score: number;
  final_score?: number;
  score_breakdown?: Record<string, number>;
  provenance_summary?: Record<string, number>;
  related_skill_hints?: Array<{
    required_skill: string;
    related_candidate_skill: string;
    provenance_status: string;
    note: string;
  }>;
  missing_required_skills?: string[];
  matched_required_skills: MatchedSkillSummary[];
  matched_preferred_skills: MatchedSkillSummary[];
  relevant_entries: RelevantEntrySummary[];
  evidence_references: SearchEvidenceRef[];
  explanation_text: string;
}

export interface CandidateSearchResponse {
  search_run_id: string;
  mode: string;
  semantic_available: boolean;
  semantic_status: string;
  parsed_query: {
    required_skills: string[];
    preferred_skills: string[];
    education_terms: string[];
    certification_terms: string[];
  };
  total_count: number;
  limit: number;
  offset: number;
  latency_ms: number;
  results: CandidateSearchResult[];
}

export interface AssessmentEvidenceRef {
  target_type: string;
  target_id: string;
  evidence_block_id: string;
  resume_id: string;
  page_number: number | null;
  source_snippet: string;
  review_status: string;
  evidence_type: string;
  evidence_purged: boolean;
}

export interface AssessmentCriterionResult {
  id: string;
  job_requirement_id: string;
  requirement_snapshot: {
    requirement_type: string;
    priority: string;
    label: string;
    skill_id: string | null;
    canonical_skill_name: string | null;
    min_years: number | null;
  };
  status: "ELIGIBLE" | "NOT_ELIGIBLE" | "INSUFFICIENT_EVIDENCE";
  evidence_refs: AssessmentEvidenceRef[];
  missing_information: string[];
  candidate_explanation: string;
  internal_explanation?: string;
}

export interface AssessmentReview {
  id: string;
  assessment_id: string;
  reviewer_id: string;
  reviewer_role: string;
  action: "APPROVED" | "HOLD" | "OVERRIDDEN";
  previous_review_status: string;
  new_review_status: string;
  previous_decision: string | null;
  new_decision: string | null;
  reason_code: string;
  rationale: string;
  created_at: string;
}

export interface CandidateAssessment {
  id: string;
  candidate_id: string;
  job_id: string;
  job_version_id: string;
  profile_extraction_id: string | null;
  resume_id: string | null;
  assessment_version: number;
  rule_engine_version: string;
  overall_status: "ELIGIBLE" | "NOT_ELIGIBLE" | "INSUFFICIENT_EVIDENCE";
  required_met_count: number;
  required_missing_count: number;
  required_unmet_count: number;
  preferred_met_count: number;
  human_review_status: "PENDING_REVIEW" | "APPROVED" | "HOLD" | "OVERRIDDEN";
  reviewed_decision: "ELIGIBLE" | "NOT_ELIGIBLE" | "INSUFFICIENT_EVIDENCE" | null;
  review_version?: number;
  evaluated_by?: string;
  created_at: string;
  idempotent_reused?: boolean;
  criterion_results: AssessmentCriterionResult[];
  reviews?: AssessmentReview[];
}

let cachedCsrfToken: string | null = null;

function setCachedCsrf(token: string | null): void {
  cachedCsrfToken = token;
  if (typeof window !== "undefined") {
    try {
      if (token) {
        window.sessionStorage.setItem("rb_csrf_token", token);
      } else {
        window.sessionStorage.removeItem("rb_csrf_token");
      }
    } catch {
      // Ignore storage access errors in constrained browser modes
    }
  }
}

function getCsrfCookie(): string | null {
  if (typeof document !== "undefined") {
    const match = document.cookie
      .split("; ")
      .find((row) => row.startsWith("rb_csrf="));
    if (match) {
      return decodeURIComponent(match.split("=")[1]);
    }
  }
  if (cachedCsrfToken) return cachedCsrfToken;
  if (typeof window !== "undefined") {
    try {
      const stored = window.sessionStorage.getItem("rb_csrf_token");
      if (stored) {
        cachedCsrfToken = stored;
        return stored;
      }
    } catch {
      // Ignore storage access errors
    }
  }
  return null;
}

async function ensureCsrfToken(): Promise<string | null> {
  const existing = getCsrfCookie();
  if (existing) return existing;
  try {
    const res = await fetch(`${API_BASE}/auth/me`, { credentials: "include" });
    if (res.ok) {
      const me = (await res.json().catch(() => null)) as { csrf_token?: string | null } | null;
      if (me?.csrf_token) {
        setCachedCsrf(me.csrf_token);
        return me.csrf_token;
      }
    }
  } catch {
    // Ignore hydrate error and let subsequent request surface any auth/network failure
  }
  return null;
}

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }

  const method = (options.method || "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = await ensureCsrfToken();
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });

  if (path === "/auth/logout" && (res.ok || res.status === 204 || res.status === 401)) {
    setCachedCsrf(null);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    throw new ApiError(
      res.status,
      err?.code || "REQUEST_FAILED",
      err?.message || `Request failed with status ${res.status}`
    );
  }
  if (data && typeof data === "object" && typeof data.csrf_token === "string" && data.csrf_token) {
    setCachedCsrf(data.csrf_token);
  }
  return data as T;
}

export async function uploadResumeFile(
  file: File,
  onProgress?: (percent: number) => void
): Promise<ResumeItem> {
  const csrf = await ensureCsrfToken();
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/resumes`);
    xhr.withCredentials = true;

    if (csrf) {
      xhr.setRequestHeader("X-CSRF-Token", csrf);
    }

    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    };

    xhr.onload = () => {
      let data: { error?: { code?: string; message?: string } } | ResumeItem | null = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        resolve(data as ResumeItem);
      } else {
        const err = (data as { error?: { code?: string; message?: string } } | null)?.error;
        reject(
          new ApiError(
            xhr.status,
            err?.code || "UPLOAD_FAILED",
            err?.message || `Upload failed with status ${xhr.status}`
          )
        );
      }
    };

    xhr.onerror = () => {
      reject(new ApiError(0, "NETWORK_ERROR", "Network error while uploading resume."));
    };

    const formData = new FormData();
    formData.append("file", file);
    xhr.send(formData);
  });
}

export interface BackgroundJobItem {
  id: string;
  job_type: string;
  idempotency_key: string | null;
  status: string;
  priority: number;
  attempts: number;
  max_attempts: number;
  run_after: string;
  locked_by: string | null;
  last_error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface BackgroundJobListResponse {
  items: BackgroundJobItem[];
  counts: Record<string, number>;
}

export interface VoiceConsent {
  id: string;
  candidate_id: string;
  job_version_id: string;
  granted: boolean;
  consent_version: string;
  purpose: string;
  granted_at: string | null;
  revoked_at: string | null;
}

export interface VoiceQuestion {
  id: string;
  job_version_id: string;
  question_order: number;
  prompt_text: string;
  rubric_criteria: Array<{
    criterion: string;
    description: string;
    expected_keywords: string[];
    max_points: number;
  }>;
  max_duration_seconds: number;
}

export interface VoiceTranscript {
  id: string;
  voice_response_id: string;
  stt_provider: string;
  stt_model_version: string;
  original_text: string;
  segments: Array<{ start_sec: number; end_sec: number; text: string }>;
  corrected_text: string | null;
  corrected_at: string | null;
}

export interface VoiceRubricAssessment {
  id: string;
  voice_response_id: string;
  rubric_version: string;
  criterion_scores: Array<{
    criterion: string;
    score: number;
    max_points: number;
    matched_keywords: string[];
    evidence_quote: string | null;
    start_sec: number | null;
    end_sec: number | null;
  }>;
  total_score: number;
  max_total_score: number;
  review_status: "PENDING_REVIEW" | "APPROVED" | "OVERRIDDEN";
  reviewed_at: string | null;
  review_rationale: string | null;
  advisory_notice: string;
}

export interface VoiceResponseItem {
  id: string;
  candidate_id: string;
  job_version_id: string;
  question_id: string;
  original_filename: string;
  detected_format: string;
  file_size_bytes: number;
  status: string;
  created_at: string;
  transcript: VoiceTranscript | null;
  rubric_assessment: VoiceRubricAssessment | null;
}

export async function listBackgroundJobs(status?: string): Promise<BackgroundJobListResponse> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch<BackgroundJobListResponse>(`/background-jobs${query}`);
}

export async function retryBackgroundJob(jobId: string): Promise<BackgroundJobItem> {
  return apiFetch<BackgroundJobItem>(`/background-jobs/${jobId}/retry`, { method: "POST" });
}

export async function exportCandidateData(): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>("/privacy/export");
}

export async function anonymizeCandidateAccount(): Promise<{ status: string }> {
  return apiFetch<{ status: string }>("/privacy/anonymize", { method: "POST" });
}

export async function getVoiceConsent(jobVersionId: string): Promise<VoiceConsent | null> {
  return apiFetch<VoiceConsent | null>(`/voice/consent/${jobVersionId}`);
}

export async function grantVoiceConsent(jobVersionId: string): Promise<VoiceConsent> {
  return apiFetch<VoiceConsent>("/voice/consent", {
    method: "POST",
    body: JSON.stringify({ job_version_id: jobVersionId }),
  });
}

export async function revokeVoiceConsent(jobVersionId: string): Promise<{ status: string }> {
  return apiFetch<{ status: string }>("/voice/consent/revoke", {
    method: "POST",
    body: JSON.stringify({ job_version_id: jobVersionId }),
  });
}

export async function listVoiceQuestions(jobVersionId: string): Promise<VoiceQuestion[]> {
  return apiFetch<VoiceQuestion[]>(`/voice/questions/${jobVersionId}`);
}

export async function createVoiceQuestion(payload: {
  job_version_id: string;
  question_order: number;
  prompt_text: string;
  rubric_criteria: Array<{
    criterion: string;
    description: string;
    expected_keywords: string[];
    max_points: number;
  }>;
  max_duration_seconds: number;
}): Promise<VoiceQuestion> {
  return apiFetch<VoiceQuestion>("/voice/questions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listVoiceResponses(jobVersionId?: string): Promise<VoiceResponseItem[]> {
  const query = jobVersionId ? `?job_version_id=${encodeURIComponent(jobVersionId)}` : "";
  return apiFetch<VoiceResponseItem[]>(`/voice/responses${query}`);
}

export async function uploadVoiceResponse(
  jobVersionId: string,
  questionId: string,
  file: File,
  transcriptHint?: string
): Promise<VoiceResponseItem> {
  const formData = new FormData();
  formData.append("job_version_id", jobVersionId);
  formData.append("question_id", questionId);
  if (transcriptHint?.trim()) {
    formData.append("transcript_hint", transcriptHint.trim());
  }
  formData.append("file", file);

  const csrf = await ensureCsrfToken();
  const res = await fetch(`${API_BASE}/voice/responses`, {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : {},
    body: formData,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(
      res.status,
      data?.error?.code || "VOICE_UPLOAD_FAILED",
      data?.error?.message || `Upload failed with status ${res.status}`
    );
  }
  return data as VoiceResponseItem;
}

export async function correctVoiceTranscript(
  responseId: string,
  correctedText: string
): Promise<VoiceTranscript> {
  return apiFetch<VoiceTranscript>(`/voice/responses/${responseId}/transcript`, {
    method: "PATCH",
    body: JSON.stringify({ corrected_text: correctedText }),
  });
}

export async function assessVoiceResponse(responseId: string): Promise<VoiceRubricAssessment> {
  return apiFetch<VoiceRubricAssessment>(`/voice/responses/${responseId}/assess`, {
    method: "POST",
  });
}

export async function reviewVoiceAssessment(
  responseId: string,
  payload: { action: "APPROVE" | "OVERRIDE"; review_rationale: string; override_total_score?: number }
): Promise<VoiceRubricAssessment> {
  return apiFetch<VoiceRubricAssessment>(`/voice/responses/${responseId}/review`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function deleteVoiceResponse(responseId: string): Promise<void> {
  await apiFetch<void>(`/voice/responses/${responseId}`, { method: "DELETE" });
}

export interface TalentRecordItem {
  id: string;
  external_key: string | null;
  candidate_id: string | null;
  source_import_id: string | null;
  full_name: string;
  email: string | null;
  current_title: string | null;
  employer: string | null;
  location: string | null;
  years_experience: number | null;
  skills: string[];
  qualifications: string[];
  certifications: string[];
  projects: string[];
  availability_date: string | null;
  record_status: string;
  etl_stage: string;
  extraction_confidence: number;
  completeness_score: number;
  data_quality_flags: string[];
  version: number;
  created_at: string;
  updated_at: string;
}

export interface TalentRecordPage {
  items: TalentRecordItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface ImportPreview {
  id: string;
  original_filename: string;
  file_format: string;
  file_size_bytes: number;
  detected_encoding: string | null;
  sheet_name: string | null;
  available_sheets: string[];
  headers: string[];
  suggested_mapping: Record<string, string>;
  preview_rows: Array<Record<string, unknown>>;
  estimated_total_rows: number;
  status: string;
}

export interface DataImportItem {
  id: string;
  original_filename: string;
  file_format: string;
  file_size_bytes: number;
  detected_encoding: string | null;
  sheet_name: string | null;
  status: string;
  total_rows: number;
  processed_rows: number;
  succeeded_rows: number;
  inserted_rows: number;
  updated_rows: number;
  failed_rows: number;
  skipped_rows: number;
  duplicate_rows: number;
  error_summary: string | null;
  processing_duration_ms: number | null;
  created_at: string;
}

export interface DataImportRowItem {
  id: string;
  row_number: number;
  etl_stage: string;
  outcome: string;
  raw_payload: Record<string, unknown>;
  errors: Array<{ field?: string; code?: string; message?: string }>;
}

export interface DataExportItem {
  id: string;
  export_format: string;
  status: string;
  row_count: number;
  file_size_bytes: number;
  include_sensitive: boolean;
  error_message: string | null;
  created_at: string;
}

export interface EtlAnalytics {
  total_imports: number;
  completed_imports: number;
  failed_imports: number;
  cancelled_imports: number;
  total_talent_records: number;
  active_records: number;
  incomplete_records: number;
  needs_review_records: number;
  avg_completeness_score: number;
  avg_extraction_confidence: number;
  total_duplicate_rows_seen: number;
  avg_import_duration_ms: number;
  talent_graph_nodes: number;
  talent_graph_edges: number;
  search_documents_count: number;
  recent_runs: Array<Record<string, unknown>>;
}

export interface GraphEdgeItem {
  id: string;
  edge_type: string;
  target_node_type: string;
  target_label: string;
  provenance_status: string;
  source_system: string;
  confidence: number;
}

export interface SubjectGraphProfile {
  subject_id: string;
  subject_type: string;
  label: string;
  skills: GraphEdgeItem[];
  qualifications: GraphEdgeItem[];
  experience: GraphEdgeItem[];
  employers: GraphEdgeItem[];
  projects: GraphEdgeItem[];
  certifications: GraphEdgeItem[];
  total_edges: number;
}

export interface RoleFitMatch {
  subject_id: string;
  subject_type: string;
  full_name: string;
  current_title: string | null;
  employer: string | null;
  years_experience: number | null;
  matched_required_skills: Array<{ skill: string; provenance_status: string; confidence: number }>;
  related_skill_hints: Array<{ required_skill: string; related_candidate_skills: string[] }>;
  missing_required_skills: string[];
  matched_preferred_skills: string[];
  fit_score: number;
  provenance_summary: Record<string, number>;
  explanation: string;
  advisory_notice: string;
}

export interface SkillDemandItem {
  skill_name: string;
  required_demand_count: number;
  preferred_demand_count: number;
  verified_or_explicit_supply: number;
  extracted_supply: number;
  total_supply: number;
  supply_gap: number;
}

export async function listWorkspaceRecords(params: {
  limit?: number;
  offset?: number;
  search?: string;
  record_status?: string;
  location?: string;
  employer?: string;
  skill?: string;
  min_years?: string;
  sort_by?: string;
  sort_dir?: string;
}): Promise<TalentRecordPage> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== "") qs.set(k, String(v));
  });
  return apiFetch<TalentRecordPage>(`/workspace/records?${qs.toString()}`);
}

export async function createWorkspaceRecord(payload: {
  external_key?: string | null;
  full_name: string;
  email?: string | null;
  current_title?: string | null;
  employer?: string | null;
  location?: string | null;
  years_experience?: number | null;
  skills?: string[];
  qualifications?: string[];
}): Promise<TalentRecordItem> {
  return apiFetch<TalentRecordItem>("/workspace/records", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function bulkUpdateWorkspaceRecords(payload: {
  record_ids?: string[];
  batch_edits?: Array<{ id: string; expected_version: number; changes: Record<string, unknown> }>;
  updates?: Record<string, unknown>;
  find_replace?: { field: string; find_text: string; replace_text: string } | null;
}): Promise<{ updated_count: number }> {
  return apiFetch<{ updated_count: number }>("/workspace/records/bulk-update", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function pasteWorkspaceRows(rawText: string, format: "tsv" | "csv" | "json"): Promise<{ inserted_count: number }> {
  return apiFetch<{ inserted_count: number }>("/workspace/records/paste", {
    method: "POST",
    body: JSON.stringify({ raw_tsv_or_json: rawText, format }),
  });
}

export async function bulkDeleteWorkspaceRecords(recordIds: string[], confirm: boolean): Promise<{ affected_count: number; confirmed: boolean }> {
  return apiFetch<{ affected_count: number; confirmed: boolean }>("/workspace/records/bulk-delete", {
    method: "POST",
    body: JSON.stringify({ record_ids: recordIds, confirm }),
  });
}

export async function requestWorkspaceExport(payload: {
  export_format: "csv" | "xlsx" | "json" | "jsonl";
  selected_ids?: string[];
  search?: string;
  record_status?: string;
  include_sensitive?: boolean;
  run_immediately?: boolean;
}): Promise<DataExportItem> {
  return apiFetch<DataExportItem>("/workspace/exports", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listWorkspaceExports(): Promise<DataExportItem[]> {
  return apiFetch<DataExportItem[]>("/workspace/exports");
}

export async function uploadImportPreview(file: File): Promise<ImportPreview> {
  const form = new FormData();
  form.append("file", file);
  const csrf = await ensureCsrfToken();
  const res = await fetch(`${API_BASE}/imports/preview`, {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : {},
    body: form,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new ApiError(res.status, data?.error?.code || "PREVIEW_FAILED", data?.error?.message || "Preview failed");
  }
  return data as ImportPreview;
}

export async function switchImportSheet(importId: string, sheetName: string): Promise<ImportPreview> {
  return apiFetch<ImportPreview>(`/imports/${importId}/sheet?sheet_name=${encodeURIComponent(sheetName)}`, {
    method: "POST",
  });
}

export async function validateImportDataset(importId: string, config: Record<string, unknown>) {
  return apiFetch<{
    total_checked: number;
    valid_rows: number;
    invalid_rows: number;
    duplicate_rows: number;
    missing_required_fields: string[];
    can_proceed: boolean;
  }>(`/imports/${importId}/validate`, {
    method: "POST",
    body: JSON.stringify(config),
  });
}

export async function executeImportDataset(importId: string, config: Record<string, unknown>): Promise<DataImportItem> {
  return apiFetch<DataImportItem>(`/imports/${importId}/execute`, {
    method: "POST",
    body: JSON.stringify(config),
  });
}

export async function cancelImportRun(importId: string): Promise<DataImportItem> {
  return apiFetch<DataImportItem>(`/imports/${importId}/cancel`, { method: "POST" });
}

export async function retryImportFailures(importId: string): Promise<DataImportItem> {
  return apiFetch<DataImportItem>(`/imports/${importId}/retry-failures`, { method: "POST" });
}

export async function listImportHistory(): Promise<DataImportItem[]> {
  return apiFetch<DataImportItem[]>("/imports");
}

export async function listImportFailedRows(importId: string): Promise<DataImportRowItem[]> {
  return apiFetch<DataImportRowItem[]>(`/imports/${importId}/rows?limit=100`);
}

export async function getEtlAnalytics(): Promise<EtlAnalytics> {
  return apiFetch<EtlAnalytics>("/etl/analytics");
}

export async function syncTalentGraph(): Promise<{ nodes_upserted: number; edges_upserted: number }> {
  return apiFetch<{ nodes_upserted: number; edges_upserted: number }>("/talent-graph/sync", { method: "POST" });
}

export async function getJobRoleMatches(
  jobVersionId: string,
  params?: { min_years?: string; qualification?: string; provenance?: string }
): Promise<{ job_title: string; total_candidates_evaluated: number; items: RoleFitMatch[] }> {
  const qs = new URLSearchParams();
  if (params?.min_years) qs.set("min_years", params.min_years);
  if (params?.qualification) qs.set("qualification", params.qualification);
  if (params?.provenance) qs.set("provenance", params.provenance);
  return apiFetch(`/talent-graph/jobs/${jobVersionId}/matches?${qs.toString()}`);
}

export async function getSubjectGraphProfile(subjectId: string): Promise<SubjectGraphProfile> {
  return apiFetch<SubjectGraphProfile>(`/talent-graph/candidates/${subjectId}/profile`);
}

export async function discoverRelatedSkills(skillName: string): Promise<{
  skill_name: string;
  related_skills: Array<{ skill_name: string; relationship: string; provenance_status: string; co_occurrence_count: number }>;
}> {
  return apiFetch(`/talent-graph/skills/${encodeURIComponent(skillName)}/related`);
}

export async function getSkillDemandAnalytics(): Promise<{
  items: SkillDemandItem[];
  top_employers: Array<{ employer: string; talent_count: number }>;
}> {
  return apiFetch("/talent-graph/analytics/skill-demand");
}

export type ContractEntityType =
  | "candidate"
  | "job"
  | "application"
  | "skill"
  | "credential"
  | "evidence";

export interface ContractFieldSpec {
  field_type: "string" | "number" | "integer" | "boolean" | "array" | "date" | "uuid";
  required: boolean;
  nullable: boolean;
  unique: boolean;
  allowed_values?: string[] | null;
  min_value?: number | null;
  max_value?: number | null;
}

export interface DataContractItem {
  id: string;
  tenant_key: string;
  entity_type: string;
  version: number;
  compatibility_mode: string;
  status: string;
  schema_json: { fields?: Record<string, ContractFieldSpec> };
  description: string | null;
  created_at: string;
}

export interface ContractCompatibilityResult {
  compatible: boolean;
  breaking_changes: string[];
  non_breaking_changes: string[];
}

export interface ContractValidationResult {
  entity_type: string;
  contract_version: number;
  valid_count: number;
  invalid_count: number;
  issues: Array<{
    row_index: number;
    field: string;
    code: string;
    message: string;
  }>;
}

export interface DataLineageEventItem {
  id: string;
  tenant_key: string;
  source_type: string;
  source_id: string;
  source_row_ref: string | null;
  transformation_stage: string;
  target_type: string;
  target_id: string;
  contract_entity: string | null;
  contract_version: number | null;
  status: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface IntegrationObservabilityMetrics {
  tenant_key: string;
  total_imports: number;
  active_talent_records: number;
  lineage_events_count: number;
}

export interface IntegrationConnectionItem {
  id: string;
  tenant_key: string;
  provider_key: string;
  adapter_type: string;
  display_name: string;
  endpoint_url: string | null;
  auth_mode: string;
  secret_configured: boolean;
  secret_env_var: string | null;
  is_enabled: boolean;
  config_json: Record<string, unknown>;
  last_status: string;
  last_checked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface WebhookDeliveryItem {
  id: string;
  tenant_key: string;
  provider_key: string;
  delivery_id: string;
  event_type: string;
  signature_valid: boolean;
  status: string;
  payload_sha256: string;
  records_affected: number;
  error_message: string | null;
  received_at: string;
}

export async function listDataContracts(): Promise<DataContractItem[]> {
  return apiFetch<DataContractItem[]>("/integrations/contracts");
}

export async function checkContractCompatibility(payload: {
  entity_type: ContractEntityType;
  compatibility_mode: "BACKWARD" | "STRICT";
  description?: string | null;
  fields: Record<string, ContractFieldSpec>;
}): Promise<ContractCompatibilityResult> {
  return apiFetch<ContractCompatibilityResult>("/integrations/contracts/compatibility", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function publishContractVersion(payload: {
  entity_type: ContractEntityType;
  compatibility_mode: "BACKWARD" | "STRICT";
  description?: string | null;
  fields: Record<string, ContractFieldSpec>;
}): Promise<DataContractItem> {
  return apiFetch<DataContractItem>("/integrations/contracts", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function validateRecordsAgainstContract(payload: {
  entity_type: ContractEntityType;
  version?: number | null;
  records: Array<Record<string, unknown>>;
}): Promise<ContractValidationResult> {
  return apiFetch<ContractValidationResult>("/integrations/contracts/validate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listDataLineage(params?: {
  source_id?: string;
  target_id?: string;
  limit?: number;
}): Promise<DataLineageEventItem[]> {
  const qs = new URLSearchParams();
  if (params?.source_id) qs.set("source_id", params.source_id);
  if (params?.target_id) qs.set("target_id", params.target_id);
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<DataLineageEventItem[]>(`/integrations/lineage${suffix}`);
}

export async function getIntegrationObservabilityMetrics(): Promise<IntegrationObservabilityMetrics> {
  return apiFetch<IntegrationObservabilityMetrics>("/integrations/metrics");
}

export async function listIntegrationConnections(): Promise<IntegrationConnectionItem[]> {
  return apiFetch<IntegrationConnectionItem[]>("/integrations/connections");
}

export async function upsertIntegrationConnection(payload: {
  provider_key: string;
  adapter_type: "ats_rest" | "webhook_inbound" | "webhook_outbound" | "storage" | "registry";
  display_name: string;
  endpoint_url?: string | null;
  auth_mode: "hmac_webhook" | "bearer_env" | "api_key_env" | "none";
  secret_env_var?: string | null;
  is_enabled: boolean;
  config_json?: Record<string, unknown>;
}): Promise<IntegrationConnectionItem> {
  return apiFetch<IntegrationConnectionItem>("/integrations/connections", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function syncIntegrationConnection(
  providerKey: string
): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>(
    `/integrations/connections/${encodeURIComponent(providerKey)}/sync`,
    { method: "POST" }
  );
}

export async function deleteIntegrationConnection(providerKey: string): Promise<void> {
  return apiFetch<void>(`/integrations/connections/${encodeURIComponent(providerKey)}`, {
    method: "DELETE",
  });
}

export async function listWebhookDeliveries(limit = 50): Promise<WebhookDeliveryItem[]> {
  return apiFetch<WebhookDeliveryItem[]>(`/integrations/webhooks/deliveries?limit=${limit}`);
}

export type EvalType = "retrieval" | "rag" | "agent";
export type FeedbackVerdict =
  | "HELPFUL"
  | "INACCURATE"
  | "UNSUPPORTED_CLAIM"
  | "MISSING_EVIDENCE"
  | "RANKING_MISMATCH"
  | "NEEDS_CORRECTION";

export interface AiEvaluationDatasetItem {
  id: string;
  tenant_key: string;
  dataset_key: string;
  version: string;
  eval_type: EvalType;
  source_kind: "synthetic" | "real";
  title: string;
  description: string | null;
  content_hash: string;
  is_active: boolean;
  created_at: string;
}

export interface AiEvaluationRunItem {
  id: string;
  tenant_key: string;
  dataset_id: string | null;
  eval_type: EvalType;
  dataset_key: string;
  dataset_version: string;
  source_kind: "synthetic" | "real";
  model_provider: string;
  model_name: string;
  model_version: string;
  status: string;
  regression_detected: boolean;
  baseline_run_id: string | null;
  metrics_json: Record<string, unknown>;
  regression_deltas_json: Record<string, number>;
  case_results_json: Array<Record<string, unknown>>;
  duration_ms: number;
  created_at: string;
}

export interface ModelInvocationLogItem {
  id: string;
  tenant_key: string;
  operation_type: string;
  provider_key: string;
  model_name: string;
  model_version: string;
  status: string;
  fallback_used: boolean;
  structured_output_valid: boolean;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  estimated_cost_usd: number | null;
  error_code: string | null;
  error_message: string | null;
  workflow_id: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface ProviderHealthItem {
  provider_key: string;
  model_name: string;
  model_version: string;
  configured: boolean;
  pricing_configured: boolean;
  timeout_seconds: number;
  max_retries: number;
  fallback_provider: string;
  recent_invocations: number;
  recent_fallback_rate: number;
  recent_avg_latency_ms: number;
}

export interface AiHumanFeedbackItem {
  id: string;
  tenant_key: string;
  target_type: string;
  target_id: string;
  evaluation_run_id: string | null;
  verdict: string;
  correction_note: string;
  expected_evidence_ids_json: string[];
  review_status: string;
  submitted_role: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface MLOpsOverviewResponse {
  tenant_key: string;
  latest_runs: Record<string, AiEvaluationRunItem>;
  providers: ProviderHealthItem[];
  telemetry_summary: {
    total_invocations: number;
    avg_latency_ms: number;
    fallback_rate: number;
    structured_output_valid_rate: number;
    total_prompt_tokens: number;
    total_completion_tokens: number;
    total_estimated_cost_usd: number | null;
  };
  pending_feedback_count: number;
  auto_training_enabled: boolean;
  governance_note: string;
}

export async function getMLOpsOverview(): Promise<MLOpsOverviewResponse> {
  return apiFetch<MLOpsOverviewResponse>("/mlops/overview");
}

export async function listEvalDatasets(): Promise<AiEvaluationDatasetItem[]> {
  return apiFetch<AiEvaluationDatasetItem[]>("/mlops/datasets");
}

export async function listEvalRuns(evalType?: EvalType): Promise<AiEvaluationRunItem[]> {
  const q = evalType ? `?eval_type=${encodeURIComponent(evalType)}` : "";
  return apiFetch<AiEvaluationRunItem[]>(`/mlops/runs${q}`);
}

export async function executeEvalRun(payload: {
  eval_type: EvalType;
  dataset_key?: string;
  dataset_version?: string;
  provider_key?: string;
}): Promise<AiEvaluationRunItem> {
  return apiFetch<AiEvaluationRunItem>("/mlops/runs/execute", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listModelInvocations(limit = 50): Promise<ModelInvocationLogItem[]> {
  return apiFetch<ModelInvocationLogItem[]>(`/mlops/invocations?limit=${limit}`);
}

export async function probeModelProvider(payload: {
  provider_key: string;
  simulate_failure: boolean;
}): Promise<Record<string, unknown>> {
  return apiFetch<Record<string, unknown>>("/mlops/providers/probe", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function listAiFeedback(): Promise<AiHumanFeedbackItem[]> {
  return apiFetch<AiHumanFeedbackItem[]>("/mlops/feedback");
}

export async function submitAiFeedback(payload: {
  target_type: "evaluation_run" | "workflow_summary" | "search_result" | "rag_output";
  target_id: string;
  evaluation_run_id?: string | null;
  verdict: FeedbackVerdict;
  correction_note: string;
  expected_evidence_ids: string[];
}): Promise<AiHumanFeedbackItem> {
  return apiFetch<AiHumanFeedbackItem>("/mlops/feedback", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function reviewAiFeedback(
  feedbackId: string,
  decision: "ACKNOWLEDGED" | "APPLIED_TO_BENCHMARK" | "DISMISSED"
): Promise<AiHumanFeedbackItem> {
  return apiFetch<AiHumanFeedbackItem>(`/mlops/feedback/${feedbackId}/review`, {
    method: "POST",
    body: JSON.stringify({ decision }),
  });
}
