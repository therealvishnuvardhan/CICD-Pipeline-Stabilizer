import type { ExcerptLine } from "@/lib/api";

export function LogExcerpt({ lines }: { lines: ExcerptLine[] }) {
  if (lines.length === 0) {
    return (
      <p className="text-sm text-muted">
        No log was captured for this failure. GitHub only serves job logs to authenticated requests, so set GITHUB_TOKEN
        in .env (or use the GitHub App) and re-analyse the run.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-xl border border-line bg-code py-2 font-mono text-xs leading-5 text-[#d3def0]">
      {lines.map((line, i) =>
        line === null ? (
          <div key={`gap-${i}`} className="select-none px-3 text-muted">
            ⋯
          </div>
        ) : (
          <div key={line.n} className={`flex whitespace-pre ${line.hl ? "bg-rose-500/20" : ""}`}>
            <span className="w-14 shrink-0 select-none pr-3 text-right text-muted">{line.n}</span>
            <span className={line.hl ? "text-rose-200" : ""}>{line.text || " "}</span>
          </div>
        ),
      )}
    </div>
  );
}
