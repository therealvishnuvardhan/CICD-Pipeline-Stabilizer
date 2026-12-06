import { CATEGORY_LABELS, STATUS_LABELS } from "@/lib/format";

const STATUS_STYLES: Record<string, string> = {
  new: "bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300",
  analyzing: "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-300",
  awaiting_review: "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  approved: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  pr_open: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300",
  resolved: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
  rejected: "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300",
  failed: "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_STYLES[status] ?? STATUS_STYLES.new}`}>
      {status === "analyzing" && <span className="mr-1 animate-pulse">●</span>}
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}

export function CategoryBadge({ category, confidence }: { category: string | null; confidence?: number | null }) {
  const label = CATEGORY_LABELS[category ?? "unknown"] ?? category;
  const heuristic = confidence == null;
  return (
    <span
      className="inline-flex items-center gap-1 rounded-full border border-slate-300 px-2 py-0.5 text-xs text-slate-700 dark:border-slate-700 dark:text-slate-300"
      title={heuristic ? "Suggested by log patterns; not yet confirmed by the agent" : "Classified by the agent"}
    >
      {label}
      <span className="text-slate-400">{heuristic ? "· suggested" : `· ${Math.round((confidence ?? 0) * 100)}%`}</span>
    </span>
  );
}
