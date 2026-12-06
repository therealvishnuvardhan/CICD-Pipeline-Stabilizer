export function timeAgo(iso: string, now: number): string {
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export const CATEGORY_LABELS: Record<string, string> = {
  code_bug: "Code / test bug",
  flaky_test: "Flaky test",
  dependency: "Dependency",
  pipeline_config: "Pipeline config",
  lint: "Lint / format / types",
  infra: "Infra / transient",
  build_tooling: "Build tooling",
  unknown: "Unknown",
};

export const STATUS_LABELS: Record<string, string> = {
  new: "New",
  analyzing: "Analyzing",
  awaiting_review: "Awaiting review",
  approved: "Approved",
  pr_open: "PR open",
  resolved: "Resolved",
  rejected: "Rejected",
  failed: "Analysis failed",
};
