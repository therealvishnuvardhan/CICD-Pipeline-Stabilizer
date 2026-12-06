"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CategoryBadge, StatusBadge } from "@/components/badges";
import { LogExcerpt } from "@/components/log-excerpt";
import { PullRequestPanel, ReviewHistory } from "@/components/pull-request-panel";
import { ReviewPanel } from "@/components/review-panel";
import { api, ApiError, type IncidentDetail as Detail } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

const CLOSED = new Set(["resolved", "rejected"]);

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

  if (error && !incident) return <p className="text-sm text-rose-600">Could not load incident: {error}</p>;
  if (!incident) return <p className="text-sm text-slate-500">Loading…</p>;

  const failure = incident.failures[selected] ?? incident.failures[0];
  const run = failure?.run;
  const analysis = incident.analysis;
  const analyzing = incident.status === "analyzing";
  const working = analyzing || incident.status === "approved";
  const closed = CLOSED.has(incident.status);

  return (
    <div className="flex max-w-5xl flex-col gap-6">
      <div>
        <Link href="/incidents" className="text-xs text-slate-500 hover:underline">
          ← Incidents
        </Link>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <StatusBadge status={incident.status} />
          <CategoryBadge category={incident.category} confidence={incident.confidence} />
          <span className="text-xs text-slate-500">
            {incident.repository.full_name} · seen {incident.occurrences}× · last {timeAgo(incident.last_seen_at, now)}
          </span>
        </div>
        <h1 className="mt-2 break-words font-mono text-lg font-semibold">{incident.summary}</h1>
        {run && (
          <p className="mt-1 text-xs text-slate-500">
            {run.workflow_name} › {failure.job_name}
            {failure.step_name ? ` › ${failure.step_name}` : ""} · branch {run.branch} · commit{" "}
            <span className="font-mono">{run.commit_sha.slice(0, 7)}</span>
            {run.url && (
              <>
                {" · "}
                <a href={run.url} target="_blank" rel="noreferrer" className="text-sky-600 hover:underline">
                  View run on GitHub ↗
                </a>
              </>
            )}
          </p>
        )}
      </div>

      <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">Diagnosis</h2>
          <div className="ml-auto flex gap-2">
            {!closed && run && (
              <button
                onClick={() => act(() => api.rerun(id), "Re-run requested on GitHub.")}
                disabled={busy}
                title="Re-run the failed jobs of this run, e.g. for a flaky test or an infrastructure blip"
                className="rounded-md border border-slate-300 px-3 py-1.5 text-xs hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
              >
                Re-run failed jobs
              </button>
            )}
            {!closed && !working && (
              <button
                onClick={() => act(() => api.resolve(id))}
                disabled={busy}
                className="rounded-md border border-slate-300 px-3 py-1.5 text-xs hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-900"
              >
                Mark resolved
              </button>
            )}
            <button
              onClick={analyze}
              disabled={busy || working}
              className="rounded-md bg-slate-900 px-3 py-1.5 text-xs text-white disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900"
            >
              {analyzing ? "Analysing…" : incident.status === "approved" ? "Opening PR…" : analysis ? "Re-analyse" : "Analyse with AI"}
            </button>
          </div>
        </div>
        {!analysis && !analyzing && (
          <p className="mt-3 text-sm text-slate-500">
            Not analysed yet. The category above is a suggestion from log patterns.
          </p>
        )}
        {notice && <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">{notice}</p>}
        {analysis?.error && <p className="mt-3 text-sm text-rose-600">Analysis failed: {analysis.error}</p>}
        {incident.status === "rejected" && (
          <p className="mt-3 text-sm text-slate-500">
            Rejected{analysis?.rejection_reason ? `: ${analysis.rejection_reason}` : "."} Re-analyse to try again.
          </p>
        )}
        {analysis?.root_cause && (
          <div className="mt-3 flex flex-col gap-3 text-sm">
            <p>{analysis.root_cause}</p>
            {analysis.evidence && analysis.evidence.length > 0 && (
              <ul className="list-disc pl-5 text-slate-600 dark:text-slate-400">
                {analysis.evidence.map((e, i) => (
                  <li key={i} className="break-words">
                    {e}
                  </li>
                ))}
              </ul>
            )}
            {analysis.suggested_action && (
              <p className="rounded-md bg-slate-50 p-3 text-slate-700 dark:bg-slate-900 dark:text-slate-300">
                <span className="font-medium">Suggested action: </span>
                {analysis.suggested_action}
              </p>
            )}
          </div>
        )}
        {analysis?.steps && analysis.steps.length > 0 && (
          <details className="mt-3 text-xs text-slate-500" open={analyzing}>
            <summary className="cursor-pointer">Agent steps ({analysis.steps.length})</summary>
            <ol className="mt-2 flex flex-col gap-1 border-l border-slate-200 pl-3 dark:border-slate-800">
              {analysis.steps.map((s, i) => (
                <li key={i}>
                  <span className="font-mono text-slate-400">{s.node}</span> {s.message}
                </li>
              ))}
            </ol>
          </details>
        )}
      </section>

      <PullRequestPanel pulls={incident.pull_requests} now={now} />
      <ReviewPanel key={incident.patches[0]?.id ?? "none"} incident={incident} onChanged={load} />
      <ReviewHistory approvals={incident.approvals} now={now} />

      <section className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold">Log excerpt</h2>
          {incident.failures.length > 1 && (
            <select
              aria-label="Occurrence"
              value={selected}
              onChange={(e) => setSelected(Number(e.target.value))}
              className="rounded-md border border-slate-300 bg-transparent px-2 py-1 text-xs dark:border-slate-700"
            >
              {incident.failures.map((f, i) => (
                <option key={f.id} value={i}>
                  {timeAgo(f.created_at, now)} · {f.run.commit_sha.slice(0, 7)}
                </option>
              ))}
            </select>
          )}
          {failure?.redactions > 0 && (
            <span className="text-xs text-amber-600">{failure.redactions} secret(s) redacted</span>
          )}
          {failure?.has_log && (
            <a
              href={api.logUrl(failure.id)}
              target="_blank"
              rel="noreferrer"
              className="ml-auto text-xs text-sky-600 hover:underline"
            >
              Full log ↗
            </a>
          )}
        </div>
        {failure && <LogExcerpt lines={failure.excerpt} />}
      </section>
    </div>
  );
}
