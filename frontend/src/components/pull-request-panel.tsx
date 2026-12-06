import type { ApprovalRecord, PullRequest } from "@/lib/api";
import { timeAgo } from "@/lib/format";

const CI: Record<string, [string, string]> = {
  success: ["✓ CI passed", "text-emerald-600"],
  failure: ["✗ CI failed", "text-rose-600"],
  pending: ["● CI running", "text-amber-600"],
};

const STATE: Record<PullRequest["state"], [string, string]> = {
  open: ["Open", "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300"],
  merged: ["Merged", "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-300"],
  closed: ["Closed", "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"],
};

const DECISION: Record<ApprovalRecord["decision"], string> = {
  approve: "approved",
  reject: "rejected",
  regenerate: "requested changes",
};

export function PullRequestPanel({ pulls, now }: { pulls: PullRequest[]; now: number }) {
  if (pulls.length === 0) return null;
  return (
    <section className="flex flex-col gap-3 rounded-xl border border-slate-200 p-5 dark:border-slate-800">
      <h2 className="text-sm font-semibold">Pull request{pulls.length > 1 ? "s" : ""}</h2>
      {pulls.map((pr) => {
        const [ciLabel, ciStyle] = CI[pr.ci_status ?? "pending"] ?? CI.pending;
        const [stateLabel, stateStyle] = STATE[pr.state];
        return (
          <div key={pr.id} className="flex flex-col gap-2 text-sm">
            <div className="flex flex-wrap items-center gap-3">
              <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${stateStyle}`}>{stateLabel}</span>
              <a href={pr.url} target="_blank" rel="noreferrer" className="font-medium text-sky-600 hover:underline">
                #{pr.provider_pr_number} ↗
              </a>
              <span className="font-mono text-xs text-slate-500">
                {pr.branch} → {pr.base_branch}
              </span>
              {pr.state === "open" && <span className={`text-xs ${ciStyle}`}>{ciLabel}</span>}
              <span className="ml-auto text-xs text-slate-500">opened {timeAgo(pr.created_at, now)}</span>
            </div>
            {Object.keys(pr.checks).length > 0 && (
              <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                {Object.entries(pr.checks).map(([name, result]) => (
                  <li key={name}>
                    <span className={result === "success" ? "text-emerald-600" : result === "failure" ? "text-rose-600" : ""}>
                      {result === "success" ? "✓" : result === "failure" ? "✗" : "●"}
                    </span>{" "}
                    {name}
                  </li>
                ))}
              </ul>
            )}
            {pr.state === "open" && pr.ci_status === "failure" && (
              <p className="text-xs text-rose-600">
                The fix did not make CI pass. Review the PR checks, then close it and request a new patch.
              </p>
            )}
          </div>
        );
      })}
    </section>
  );
}

export function ReviewHistory({ approvals, now }: { approvals: ApprovalRecord[]; now: number }) {
  if (approvals.length === 0) return null;
  return (
    <details className="text-xs text-slate-500">
      <summary className="cursor-pointer">Review history ({approvals.length})</summary>
      <ul className="mt-2 flex flex-col gap-1 border-l border-slate-200 pl-3 dark:border-slate-800">
        {approvals.map((a) => (
          <li key={a.id}>
            <span className="font-medium text-slate-700 dark:text-slate-300">{a.actor}</span> {DECISION[a.decision]}
            {a.edited_diff && " with edits"} · {timeAgo(a.created_at, now)}
            {a.feedback && <span className="block italic">“{a.feedback}”</span>}
          </li>
        ))}
      </ul>
    </details>
  );
}
