export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api/v1";

export interface User {
  id: string;
  email: string;
  roles: string[];
  is_active: boolean;
  created_at: string;
  candidate_id: string | null;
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
  error_code: string | null;
  created_at: string;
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

function getCsrfCookie(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split("; ")
    .find((row) => row.startsWith("rb_csrf="));
  return match ? decodeURIComponent(match.split("=")[1]) : null;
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
    const csrf = getCsrfCookie();
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });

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
  return data as T;
}

export function uploadResumeFile(
  file: File,
  onProgress?: (percent: number) => void
): Promise<ResumeItem> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/resumes`);
    xhr.withCredentials = true;

    const csrf = getCsrfCookie();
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
