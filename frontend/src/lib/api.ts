export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws/events";

export type ReadyResponse = { status: "ok" | "degraded"; checks: Record<string, string> };

export type Repository = {
  id: string;
  provider: string;
  owner: string;
  name: string;
  full_name: string;
  default_branch: string;
  enabled: boolean;
  installation_id: number | null;
  created_at: string;
  open_incidents: number;
};

export type Run = {
  id: string;
  provider_run_id: number;
  run_attempt: number;
  workflow_name: string;
  workflow_path: string | null;
  commit_sha: string;
  branch: string | null;
  conclusion: string | null;
  url: string | null;
  started_at: string | null;
};

export type ExcerptLine = { n: number; text: string; hl: boolean } | null;

export type Failure = {
  id: string;
  job_name: string;
  job_url: string | null;
  step_name: string | null;
  primary_error: string | null;
  error_signature: string | null;
  category_hint: string | null;
  redactions: number;
  created_at: string;
  has_log: boolean;
  run: Run;
};

export type FailureDetail = Failure & { excerpt: ExcerptLine[] };

export type Patch = {
  id: string;
  version: number;
  diff: string;
  rationale: Record<string, unknown>;
  risk_level: string | null;
  files_changed: string[];
  validation_status: string;
  validation_output: string | null;
  model: string | null;
  prompt_version: string | null;
  tokens_used: number | null;
  created_at: string;
};

export type IncidentSummary = {
  id: string;
  status: string;
  category: string | null;
  confidence: number | null;
  summary: string | null;
  occurrences: number;
  created_at: string;
  last_seen_at: string;
  repository: Repository;
  latest_failure: Failure | null;
};

export type Analysis = {
  category?: string;
  confidence?: number;
  summary?: string;
  root_cause?: string;
  evidence?: string[];
  suggested_action?: string;
  steps?: { node: string; message: string; at: string }[];
  error?: string;
  model?: string;
  tokens_used?: number;
};

export type IncidentDetail = IncidentSummary & {
  root_cause: string | null;
  analysis: Analysis | null;
  failures: FailureDetail[];
  patches: Patch[];
};

export type Stats = {
  open_incidents: number;
  awaiting_review: number;
  total_incidents: number;
  repositories: number;
  by_category: Record<string, number>;
  by_status: Record<string, number>;
};

export type LiveEvent = { type: string; incident_id?: string; [key: string]: unknown };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    cache: "no-store",
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message);
  }
  return (await res.json()) as T;
}

export const api = {
  ready: (signal?: AbortSignal) =>
    fetch(`${API_URL}/health/ready`, { signal, cache: "no-store" }).then((r) => r.json() as Promise<ReadyResponse>),
  stats: () => request<Stats>("/api/stats"),
  incidents: (params: Record<string, string> = {}) =>
    request<{ items: IncidentSummary[]; total: number }>(`/api/incidents?${new URLSearchParams(params)}`),
  incident: (id: string) => request<IncidentDetail>(`/api/incidents/${id}`),
  analyze: (id: string) => request<{ status: string }>(`/api/incidents/${id}/analyze`, { method: "POST" }),
  repos: () => request<Repository[]>("/api/repos"),
  connectRepo: (repo: string) => request<Repository>("/api/repos", { method: "POST", body: JSON.stringify({ repo }) }),
  updateRepo: (id: string, body: { enabled: boolean }) =>
    request<Repository>(`/api/repos/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  analyzeUrl: (url: string) =>
    request<{ status: string; repo: string; run_id: string }>("/api/analyze-url", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  logUrl: (failureId: string) => `${API_URL}/api/failures/${failureId}/log`,
};
