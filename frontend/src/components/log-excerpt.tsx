import type { ExcerptLine } from "@/lib/api";

export function LogExcerpt({ lines }: { lines: ExcerptLine[] }) {
  if (lines.length === 0) {
    return <p className="text-sm text-slate-500">
        No log was captured for this failure. GitHub only serves job logs to authenticated requests, so set
        GITHUB_TOKEN in .env (or use the GitHub App) and re-analyse the run.
      </p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-slate-950 py-2 font-mono text-xs leading-5 text-slate-200 dark:border-slate-800">
      {lines.map((line, i) =>
        line === null ? (
          <div key={`gap-${i}`} className="select-none px-3 text-slate-500">
            ⋯
          </div>
        ) : (
          <div key={line.n} className={`flex whitespace-pre ${line.hl ? "bg-rose-500/20" : ""}`}>
            <span className="w-14 shrink-0 select-none pr-3 text-right text-slate-500">{line.n}</span>
            <span className={line.hl ? "text-rose-200" : ""}>{line.text || " "}</span>
          </div>
        ),
      )}
    </div>
  );
}
