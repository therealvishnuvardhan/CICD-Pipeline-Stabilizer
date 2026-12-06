"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CategoryBadge, StatusBadge } from "@/components/badges";
import { DiffView } from "@/components/diff-view";
import { LogExcerpt } from "@/components/log-excerpt";
import { api, type IncidentDetail as Detail } from "@/lib/api";
import { timeAgo } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

const VALIDATION_STYLES: Record<string, string> = {
  applies: "text-emerald-600",
  verified: "text-emerald-600",
  failed: "text-rose-600",
  pending: "text-slate-500",
};

export function IncidentDetail({ id }: { id: string }) {
  const [incident, setIncident] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0); // set after data loads: Date.now() is not allowed during prerender
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);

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

  const analyze = async () => {
    setBusy(true);
    try {
      await api.analyze(id);
      load();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (error && !incident) return <p className="text-sm text-rose-600">Could not load incident: {error}</p>;
  if (!incident) return <p className="text-sm text-slate-500">Loading…</p>;

  const failure = incident.failures[selected] ?? incident.failures[0];
  const run = failure?.run;
  const analysis = incident.analysis;
  const patch = incident.patches[0];
  const analyzing = incident.status === "analyzing";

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

      {/* Phase 2: the agent's diagnosis */}
      <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
        <div className="flex items-center gap-3">
          <h2 className="text-sm font-semibold">Diagnosis</h2>
          <button
            onClick={analyze}
            disabled={busy || analyzing}
            className="ml-auto rounded-md bg-slate-900 px-3 py-1.5 text-xs text-white disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900"
          >
            {analyzing ? "Analysing…" : analysis ? "Re-analyse" : "Analyse with AI"}
          </button>
        </div>
        {!analysis && !analyzing && (
          <p className="mt-3 text-sm text-slate-500">
            Not analysed yet. The category above is a suggestion from log patterns.
          </p>
        )}
        {analysis?.error && <p className="mt-3 text-sm text-rose-600">Analysis failed: {analysis.error}</p>}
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

      {patch && (
        <section className="flex flex-col gap-3 rounded-xl border border-slate-200 p-5 dark:border-slate-800">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-sm font-semibold">Proposed patch</h2>
            <span className="text-xs text-slate-500">v{patch.version}</span>
            {patch.risk_level && <span className="text-xs text-slate-500">risk: {patch.risk_level}</span>}
            <span className={`text-xs ${VALIDATION_STYLES[patch.validation_status] ?? "text-slate-500"}`}>
              {patch.validation_status === "applies"
                ? "✓ applies cleanly"
                : patch.validation_status === "failed"
                  ? "✗ does not apply"
                  : patch.validation_status}
            </span>
            <span className="ml-auto text-xs text-slate-500">Approve &amp; create PR arrives in Phase 3</span>
          </div>
          {typeof patch.rationale.explanation === "string" && (
            <p className="text-sm">{patch.rationale.explanation}</p>
          )}
          <DiffView diff={patch.diff} />
          {patch.validation_output && patch.validation_status === "failed" && (
            <pre className="whitespace-pre-wrap text-xs text-rose-600">{patch.validation_output}</pre>
          )}
        </section>
      )}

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
