import type { ApprovalRecord, PullRequest } from "@/lib/api";
import { timeAgo } from "@/lib/format";

const CI: Record<string, [string, string]> = {
  success: ["✓ CI passed", "text-teal"],
  failure: ["✗ CI failed", "text-coral"],
  pending: ["● CI running", "text-ochre"],
};

const STATE: Record<PullRequest["state"], [string, string]> = {
  open: ["Open", "bg-teal/15 text-teal"],
  merged: ["Merged", "bg-violet/15 text-violet"],
  closed: ["Closed", "bg-inner text-muted"],
};

const DECISION: Record<ApprovalRecord["decision"], string> = {
  approve: "approved",
  reject: "rejected",
  regenerate: "requested changes",
};

export function PullRequestPanel({ pulls, now }: { pulls: PullRequest[]; now: number }) {
  if (pulls.length === 0) return null;
  return (
    <section data-enter className="flex flex-col gap-3 card p-5">
      <h2 className="text-sm font-extrabold tracking-tight">Pull request{pulls.length > 1 ? "s" : ""}</h2>
      {pulls.map((pr) => {
        const [ciLabel, ciStyle] = CI[pr.ci_status ?? "pending"] ?? CI.pending;
        const [stateLabel, stateStyle] = STATE[pr.state];
        return (
          <div key={pr.id} className="flex flex-col gap-2 text-sm">
            <div className="flex flex-wrap items-center gap-3">
              <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${stateStyle}`}>{stateLabel}</span>
              <a href={pr.url} target="_blank" rel="noreferrer" className="font-medium link">
                #{pr.provider_pr_number} ↗
              </a>
              <span className="font-mono text-xs text-muted">
                {pr.branch} → {pr.base_branch}
              </span>
              {pr.state === "open" && <span className={`text-xs ${ciStyle}`}>{ciLabel}</span>}
              <span className="ml-auto text-xs text-muted">opened {timeAgo(pr.created_at, now)}</span>
            </div>
            {Object.keys(pr.checks).length > 0 && (
              <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                {Object.entries(pr.checks).map(([name, result]) => (
                  <li key={name}>
                    <span className={result === "success" ? "text-teal" : result === "failure" ? "text-coral" : ""}>
                      {result === "success" ? "✓" : result === "failure" ? "✗" : "●"}
                    </span>{" "}
                    {name}
                  </li>
                ))}
              </ul>
            )}
            {pr.state === "open" && pr.ci_status === "failure" && (
              <p className="text-xs text-coral">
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
    <details className="text-xs text-muted">
      <summary className="cursor-pointer">Review history ({approvals.length})</summary>
      <ul className="mt-2 flex flex-col gap-1 border-l border-line pl-3">
        {approvals.map((a) => (
          <li key={a.id}>
            <span className="font-medium text-ink">{a.actor}</span> {DECISION[a.decision]}
            {a.edited_diff && " with edits"} · {timeAgo(a.created_at, now)}
            {a.feedback && <span className="block italic">“{a.feedback}”</span>}
          </li>
        ))}
      </ul>
    </details>
  );
}
