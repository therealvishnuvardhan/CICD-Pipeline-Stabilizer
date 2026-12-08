"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CategoryBadge, StatusBadge } from "@/components/badges";
import { LogExcerpt } from "@/components/log-excerpt";
import { PullRequestPanel, ReviewHistory } from "@/components/pull-request-panel";
import { RelatedIncidents } from "@/components/related-incidents";
import { ReviewPanel } from "@/components/review-panel";
import { api, ApiError, type IncidentDetail as Detail } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

const CLOSED = new Set(["resolved", "rejected"]);

const ERROR_HINTS: Record<string, [string, string?]> = {
  llm_quota: ["LLM quota used up", "The free tier resets daily. Try again later or raise the limit in Google AI Studio."],
  llm_unavailable: ["LLM unavailable", "Gemini kept returning errors after retries. Re-analyse in a few minutes."],
  llm_bad_output: ["Unusable model answer", "Re-analysing usually fixes this."],
  timeout: ["Timed out", "The analysis took longer than the configured limit."],
  interrupted: ["Interrupted", "The worker stopped mid-analysis (restart or crash). Re-analyse to continue."],
  github_auth: ["GitHub sign-in failed", "Check the token or GitHub App credentials in Settings."],
  github_forbidden: ["GitHub refused access", "The token or app needs access to this repository."],
  github_not_found: ["Not found on GitHub"],
  github_unavailable: ["GitHub unavailable", "GitHub returned server errors. Re-analyse shortly."],
  network: ["Network error"],
  internal: ["Internal error", "See the worker logs for details."],
};

function FailureNotice({ error, code }: { error: string; code?: string }) {
  const [title, hint] = (code && ERROR_HINTS[code]) || [code];
  return (
    <p className="mt-3 rounded-xl border border-coral/40 bg-coral/10 p-3 text-sm text-coral">
      <span className="font-semibold">Analysis failed{title ? ` · ${title}` : ""}.</span> {error}
      {hint && <span className="mt-1 block text-xs text-coral/80">{hint}</span>}
    </p>
  );
}

export function IncidentDetail({ id }: { id: string }) {
  const [incident, setIncident] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0); // set after data loads: Date.now() is not allowed during prerender
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .incident(id)
      .then((d) => {
        setIncident(d);
        setError(null);
        setNow(Date.now());
      })
      .catch((e: Error) => setError(e.message));
  }, [id]);

  useEffect(load, [load]);
  useLiveEvents((e) => {
    if (e.incident_id === id) load();
  });

  const act = async (action: () => Promise<{ status: string }>, done?: string) => {
    setBusy(true);
    setNotice(null);
    try {
      await action();
      if (done) setNotice(done);
      load();
    } catch (e) {
      const err = e as Error;
      setNotice(err instanceof ApiError && err.status === 401 ? "Sign in with GitHub to do this." : err.message);
    } finally {
      setBusy(false);
    }
  };
  const analyze = () => act(() => api.analyze(id));

  if (error && !incident) return <p className="text-sm text-coral">Could not load incident: {error}</p>;
  if (!incident) return <p className="text-sm text-muted">Loading…</p>;

  const failure = incident.failures[selected] ?? incident.failures[0];
  const run = failure?.run;
  const analysis = incident.analysis;
  const analyzing = incident.status === "analyzing";
  const working = analyzing || incident.status === "approved";
  const closed = CLOSED.has(incident.status);
  // Once a fix PR is open or merged, re-analysing would only propose the same fix again.
  const fixPr = incident.pull_requests.find((p) => p.state === "open" || p.merged);

  return (
    <div className="flex flex-col gap-4">
      <div data-enter>
        <Link href="/incidents" className="text-xs text-muted hover:underline">
          ← Incidents
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <StatusBadge status={incident.status} />
          <CategoryBadge category={incident.category} confidence={incident.confidence} />
          <span className="text-xs text-muted">
            {incident.repository.full_name} · seen {incident.occurrences}× · last {timeAgo(incident.last_seen_at, now)}
          </span>
        </div>
        <h1 className="mt-3 text-[clamp(22px,2.6vw,34px)] leading-tight font-extrabold tracking-[-0.04em] break-words">
          {incident.summary}
        </h1>
        {run && (
          <p className="mt-1 text-xs text-muted">
            {run.workflow_name} › {failure.job_name}
            {failure.step_name ? ` › ${failure.step_name}` : ""} · branch {run.branch} · commit{" "}
            <span className="font-mono">{run.commit_sha.slice(0, 7)}</span>
            {run.url && (
              <>
                {" · "}
                <a href={run.url} target="_blank" rel="noreferrer" className="link">
                  View run on GitHub ↗
                </a>
              </>
            )}
          </p>
        )}
      </div>

      <section data-enter className="card p-5">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-sm font-extrabold tracking-tight">Diagnosis</h2>
          <div className="ml-auto flex gap-2">
            {!closed && run && (
              <button
                onClick={() => act(() => api.rerun(id), "Re-run requested on GitHub.")}
                disabled={busy}
                title="Re-run the failed jobs of this run, e.g. for a flaky test or an infrastructure blip"
                className="btn btn-sm"
              >
                Re-run failed jobs
              </button>
            )}
            {!closed && !working && (
              <button onClick={() => act(() => api.resolve(id))} disabled={busy} className="btn btn-sm">
                Mark resolved
              </button>
            )}
            {fixPr ? (
              <a href={fixPr.url} target="_blank" rel="noreferrer" className="btn btn-success btn-sm">
                {fixPr.merged ? "Fixed by" : "Fix in"} PR #{fixPr.provider_pr_number} ↗
              </a>
            ) : (
              <button onClick={analyze} disabled={busy || working} className="btn btn-primary btn-sm">
                {analyzing
                  ? "Analysing…"
                  : incident.status === "approved"
                    ? "Opening PR…"
                    : analysis
                      ? "Re-analyse"
                      : "Analyse with AI"}
              </button>
            )}
          </div>
        </div>
        {!analysis && !analyzing && (
          <p className="mt-3 text-sm text-muted">
            Not analysed yet. The category above is a suggestion from log patterns.
          </p>
        )}
        {notice && <p className="mt-3 text-sm text-muted">{notice}</p>}
        {analysis?.notice && !working && <p className="mt-3 text-sm text-ochre">{analysis.notice}</p>}
        {analysis?.passed_on_rerun && (
          <p className="mt-3 rounded-xl border border-line p-3 text-sm">
            <span className="font-semibold">Passed on a re-run of the same commit.</span>{" "}
            <span className="text-muted">
              The code did not change, so this failure was flaky or an infrastructure blip
              {analysis.passed_on_rerun.run_url && (
                <>
                  {" "}
                  (
                  <a href={analysis.passed_on_rerun.run_url} target="_blank" rel="noreferrer" className="link">
                    green run ↗
                  </a>
                  )
                </>
              )}
              . Its failing tests now count towards their flaky score on the Metrics page.
            </span>
          </p>
        )}
        {analysis?.error && <FailureNotice error={analysis.error} code={analysis.error_code} />}
        {incident.status === "rejected" && (
          <p className="mt-3 text-sm text-muted">
            Rejected{analysis?.rejection_reason ? `: ${analysis.rejection_reason}` : "."} Re-analyse to try again.
          </p>
        )}
        {analysis?.root_cause && (
          <div className="mt-3 flex flex-col gap-3 text-sm">
            <p>{analysis.root_cause}</p>
            {analysis.evidence && analysis.evidence.length > 0 && (
              <ul className="list-disc pl-5 text-muted">
                {analysis.evidence.map((e, i) => (
                  <li key={i} className="break-words">
                    {e}
                  </li>
                ))}
              </ul>
            )}
            {analysis.suggested_action && (
              <p className="rounded-xl bg-inner p-3">
                <span className="font-medium">Suggested action: </span>
                {analysis.suggested_action}
              </p>
            )}
          </div>
        )}
        {analysis?.steps && analysis.steps.length > 0 && (
          <details className="mt-3 text-xs text-muted" open={analyzing}>
            <summary className="cursor-pointer">Agent steps ({analysis.steps.length})</summary>
            <ol className="mt-2 flex flex-col gap-1 border-l border-line pl-3">
              {analysis.steps.map((s, i) => (
                <li key={i}>
                  <span className="font-mono text-muted">{s.node}</span> {s.message}
                </li>
              ))}
            </ol>
          </details>
        )}
      </section>

      <PullRequestPanel pulls={incident.pull_requests} now={now} />
      <ReviewPanel key={incident.patches[0]?.id ?? "none"} incident={incident} onChanged={load} />
      <ReviewHistory approvals={incident.approvals} now={now} />

      <section data-enter className="card flex flex-col gap-3 p-5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-extrabold tracking-tight">Log excerpt</h2>
          {incident.failures.length > 1 && (
            <select
              aria-label="Occurrence"
              value={selected}
              onChange={(e) => setSelected(Number(e.target.value))}
              className="field min-h-0 rounded-full py-1 text-xs"
            >
              {incident.failures.map((f, i) => (
                <option key={f.id} value={i}>
                  {timeAgo(f.created_at, now)} · {f.run.commit_sha.slice(0, 7)}
                </option>
              ))}
            </select>
          )}
          {failure?.redactions > 0 && (
            <span className="text-xs text-ochre">{failure.redactions} secret(s) redacted</span>
          )}
          {failure?.has_log && (
            <a href={api.logUrl(failure.id)} target="_blank" rel="noreferrer" className="ml-auto text-xs link">
              Full log ↗
            </a>
          )}
        </div>
        {failure && <LogExcerpt lines={failure.excerpt} />}
      </section>

      <RelatedIncidents incidentId={incident.id} refreshKey={incident.analysis?.finished_at ?? ""} />
    </div>
  );
}
