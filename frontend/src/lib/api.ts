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
  settings?: Partial<RepoSettings>;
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
  files: PatchFile[];
  status: "proposed" | "approved" | "rejected" | "superseded";
  validation_status: string;
  validation_output: string | null;
  model: string | null;
  prompt_version: string | null;
  tokens_used: number | null;
  created_at: string;
};

export type PatchFile = { path: string; original: string | null; updated: string };

export type PullRequest = {
  id: string;
  patch_id: string;
  provider_pr_number: number;
  url: string;
  branch: string;
  base_branch: string | null;
  head_sha: string | null;
  ci_status: "pending" | "success" | "failure" | null;
  checks: Record<string, string>;
  state: "open" | "closed" | "merged";
  merged: boolean;
  created_at: string;
  closed_at: string | null;
};

export type ApprovalRecord = {
  id: string;
  patch_id: string | null;
  actor: string;
  decision: "approve" | "reject" | "regenerate";
  feedback: string | null;
  edited_diff: string | null;
  created_at: string;
};

export type ReviewDecision = {
  decision: "approve" | "reject" | "regenerate";
  patch_id?: string;
  feedback?: string;
  files?: Record<string, string>;
};

export type GitHubRepo = {
  full_name: string;
  description: string | null;
  private: boolean;
  archived: boolean;
  default_branch: string;
  language: string | null;
  pushed_at: string | null;
  html_url: string | null;
  connected_id: string | null;
  enabled: boolean;
  /** GitHub Actions workflow files; null when GitHub would not say. */
  workflows: string[] | null;
};

export type Me = { auth_enabled: boolean; user: string | null };

export type SettingsView = {
  llm: {
    provider: string;
    configured: boolean;
    model_fast: string;
    model_smart: string;
    requests_per_minute: number;
    auto_analyze: boolean;
  };
  github: {
    mode: "app" | "token" | null;
    webhook_secret_set: boolean;
    poll_interval_seconds: number;
    pr_label: string;
  };
  patch_policy: { max_files: number; max_changed_lines: number; max_attempts: number; max_tool_calls: number };
  validation?: {
    mode: "sandbox" | "ci" | "off";
    sandbox_available: boolean | null;
    timeout_seconds: number;
    memory: string;
    cpus: number;
    network: boolean;
  };
  sign_in: { enabled: boolean; allowed_users: number };
  notifications: { configured: boolean };
  tracing: { langsmith: boolean; project: string };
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
  outcome?: string | null;
  resolved_at?: string | null;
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
  error_code?: string;
  pr_error?: string;
  awaiting_review?: boolean;
  needs_code_change?: boolean;
  rejection_reason?: string;
  model?: string;
  tokens_used?: number;
  notice?: string;
  finished_at?: string;
  passed_on_rerun?: { run_url: string | null; at: string };
};

export type IncidentDetail = IncidentSummary & {
  root_cause: string | null;
  analysis: Analysis | null;
  failures: FailureDetail[];
  patches: Patch[];
  pull_requests: PullRequest[];
  approvals: ApprovalRecord[];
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
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    cache: "no-store",
    credentials: "include", // the sign-in session cookie, when GitHub sign-in is on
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
  githubRepos: () => request<GitHubRepo[]>("/api/github/repos"),
  connectRepo: (repo: string) => request<Repository>("/api/repos", { method: "POST", body: JSON.stringify({ repo }) }),
  updateRepo: (id: string, body: { enabled: boolean }) =>
    request<Repository>(`/api/repos/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  analyzeUrl: (url: string) =>
    request<{ status: string; repo: string; run_id: string }>("/api/analyze-url", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  review: (id: string, body: ReviewDecision) =>
    request<{ status: string }>(`/api/incidents/${id}/review`, { method: "POST", body: JSON.stringify(body) }),
  rerun: (id: string) => request<{ status: string }>(`/api/incidents/${id}/rerun`, { method: "POST" }),
  resolve: (id: string) => request<{ status: string }>(`/api/incidents/${id}/resolve`, { method: "POST" }),
  metrics: (days: number, repoId?: string) =>
    request<Metrics>(`/api/metrics?${new URLSearchParams({ days: String(days), ...(repoId ? { repo_id: repoId } : {}) })}`),
  flakyTests: (days: number, repoId?: string) =>
    request<FlakyTest[]>(
      `/api/flaky-tests?${new URLSearchParams({ days: String(days), ...(repoId ? { repo_id: repoId } : {}) })}`,
    ),
  related: (id: string) => request<Related>(`/api/incidents/${id}/related`),
  repoSettings: (id: string) => request<RepoSettingsResponse>(`/api/repos/${id}/settings`),
  saveRepoSettings: (id: string, body: RepoSettings) =>
    request<RepoSettingsResponse>(`/api/repos/${id}/settings`, { method: "PUT", body: JSON.stringify(body) }),
  me: () => request<Me>("/auth/me"),
  settings: () => request<SettingsView>("/api/settings"),
  loginUrl: `${API_URL}/auth/login`,
  logoutUrl: `${API_URL}/auth/logout`,
  logUrl: (failureId: string) => `${API_URL}/api/failures/${failureId}/log`,
};

// --- Phase 5: learning, flaky tests, metrics, repository policy -----------------------------------

export type DailyPoint = { date: string; runs: number; failures: number; incidents: number; tokens: number };

export type Metrics = {
  days: number;
  runs: { total: number; failed: number; failure_rate: number | null };
  incidents: {
    total: number;
    open: number;
    by_category: Record<string, number>;
    by_outcome: Record<string, number>;
  };
  mttr_hours: { median: number | null; mean: number | null; fixed_by_pr_median: number | null; resolved: number };
  reviews: {
    approved: number;
    rejected: number;
    regenerated: number;
    acceptance_rate: number | null;
    prs_opened: number;
    prs_merged: number;
  };
  validation: { verified: number; failed: number; not_validated: number; pass_rate: number | null };
  tokens: { total: number; per_incident: number | null };
  flaky_tests: number;
  recurring: {
    fingerprint: string;
    failures: number;
    incidents: number;
    error: string;
    latest_incident_id: string | null;
    repo: string | null;
  }[];
  daily: DailyPoint[];
};

export type FlakyTest = {
  repository_id: string;
  repo: string;
  test_name: string;
  framework: string | null;
  workflow_name: string;
  job_name: string;
  failures: number;
  flips: number;
  score: number;
  last_failed_at: string;
  quarantine: string;
};

export type Related = {
  recurring: {
    id: string;
    status: string;
    outcome: string | null;
    category: string | null;
    summary: string | null;
    created_at: string;
  }[];
  similar: {
    incident_id: string;
    repo: string;
    score: number;
    category: string | null;
    root_cause: string | null;
    fix_summary: string | null;
    files: string[];
    outcome: string;
    created_at: string;
  }[];
};

export type RepoSettings = {
  watched_branches: string[];
  ignored_workflows: string[];
  max_risk: "low" | "medium" | "high";
  daily_token_budget: number;
  auto_analyze: boolean | null;
};

export type RepoSettingsResponse = { settings: RepoSettings; tokens_today: number };
