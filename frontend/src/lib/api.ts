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
