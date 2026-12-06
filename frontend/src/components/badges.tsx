import { CATEGORY_LABELS, STATUS_LABELS } from "@/lib/format";

const VIOLET = "bg-violet/15 text-violet";

const STATUS_STYLES: Record<string, string> = {
  new: "bg-ochre/15 text-ochre",
  analyzing: VIOLET,
  awaiting_review: "bg-coral/14 text-coral",
  approved: "bg-teal/15 text-teal",
  pr_open: "bg-teal/15 text-teal",
  resolved: "bg-inner text-muted",
  rejected: "bg-inner text-muted",
  failed: "bg-coral/20 text-coral",
};

export function StatusBadge({ status }: { status: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-bold ${STATUS_STYLES[status] ?? STATUS_STYLES.new}`}
    >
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
      className="inline-flex items-center gap-1 rounded-full border border-line bg-inner px-2 py-0.5 text-xs font-semibold"
      title={heuristic ? "Suggested by log patterns; not yet confirmed by the agent" : "Classified by the agent"}
    >
      {label}
      <span className="text-muted">{heuristic ? "· suggested" : `· ${Math.round((confidence ?? 0) * 100)}%`}</span>
    </span>
  );
}
