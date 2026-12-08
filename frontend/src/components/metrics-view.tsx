"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, type DailyPoint, type FlakyTest, type Metrics, type Repository } from "@/lib/api";
import { CATEGORY_LABELS } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

const RANGES = [7, 30, 90] as const;
const OUTCOME_LABELS: Record<string, string> = {
  fixed_by_pr: "Fixed by our PR",
  resolved_manually: "Resolved by hand",
  passed_on_rerun: "Passed on re-run",
  patch_rejected: "Patch rejected",
};

const pct = (v: number | null) => (v == null ? "–" : `${Math.round(v * 100)}%`);
const compact = (n: number) =>
  n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 10_000 ? `${Math.round(n / 1000)}K` : n.toLocaleString();

function duration(hours: number | null): string {
  if (hours == null) return "–";
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) return `${hours.toFixed(1)} h`;
  return `${(hours / 24).toFixed(1)} d`;
}

function niceMax(v: number): number {
  if (v <= 4) return Math.max(1, Math.ceil(v));
  const step = 10 ** Math.floor(Math.log10(v));
  return Math.ceil(v / (step / 2)) * (step / 2);
}

/** Stat tile: label · value · one line of context. */
function Stat({ label, value, detail }: { label: string; value: string; detail: string }) {
  return (
    <div className="card glass-hover flex flex-col gap-1 p-4">
      <span className="text-xs text-muted">{label}</span>
      <span className="text-2xl font-semibold tracking-tight tabular-nums">{value}</span>
      <span className="text-[11px] text-muted">{detail}</span>
    </div>
  );
}

/** One series over days: thin columns from one baseline, hairline grid, per-column tooltip, table view. */
function ColumnChart({
  title,
  subtitle,
  data,
  value,
  format = (n) => n.toLocaleString(),
  tooltip,
}: {
  title: string;
  subtitle: string;
  data: DailyPoint[];
  value: (d: DailyPoint) => number;
  format?: (n: number) => string;
  tooltip: (d: DailyPoint) => string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const max = niceMax(Math.max(0, ...data.map(value)));
  const ticks = Number.isInteger(max / 2) ? [max, max / 2, 0] : [max, 0]; // counts: whole numbers only
  const day = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  const labelEvery = Math.ceil(data.length / 6);
  return (
    <section className="card flex flex-col gap-3 p-5">
      <div>
        <h2 className="text-sm font-extrabold tracking-tight">{title}</h2>
        <p className="text-xs text-muted">{subtitle}</p>
      </div>
      <div className="flex gap-2">
        <div className="flex h-40 flex-col justify-between py-0 text-right font-mono text-[10px] text-muted tabular-nums">
          {ticks.map((t) => (
            <span key={t} className="-translate-y-1/2 first:translate-y-0 last:translate-y-0">
              {format(t)}
            </span>
          ))}
        </div>
        <div className="relative flex-1">
          <div className="pointer-events-none absolute inset-0 flex flex-col justify-between" aria-hidden="true">
            {ticks.map((t) => (
              <div key={t} className="h-px bg-line" />
            ))}
          </div>
          <div
            className="relative flex h-40 items-end gap-[2px]"
            role="img"
            aria-label={`${title}: ${data.map((d) => `${day(d.date)} ${format(value(d))}`).join(", ")}`}
            onMouseLeave={() => setHover(null)}
          >
            {data.map((d, i) => {
              const v = value(d);
              return (
                <div
                  key={d.date}
                  className="group relative flex h-full flex-1 items-end justify-center"
                  onMouseEnter={() => setHover(i)}
                >
                  <div
                    className={`w-full max-w-6 rounded-t-[4px] transition-opacity ${hover !== null && hover !== i ? "opacity-40" : ""}`}
                    style={{ height: `${(v / max) * 100}%`, minHeight: v ? 2 : 0, background: "var(--ink)" }}
                  />
                  {hover === i && (
                    <div
                      role="tooltip"
                      className="pointer-events-none absolute bottom-full z-10 mb-2 w-max max-w-56 rounded-lg border border-rim bg-surface px-2.5 py-1.5 text-[11px] text-ink shadow-lg"
                    >
                      <div className="font-semibold">{day(d.date)}</div>
                      <div className="text-muted">{tooltip(d)}</div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
          <div className="mt-1 flex gap-[2px] font-mono text-[10px] text-muted" aria-hidden="true">
            {data.map((d, i) => (
              <span key={d.date} className="flex-1 text-center whitespace-nowrap">
                {i % labelEvery === 0 ? day(d.date) : ""}
              </span>
            ))}
          </div>
        </div>
      </div>
      <details>
        <summary className="cursor-pointer text-xs text-muted hover:text-ink">Show as table</summary>
        <table className="mt-2 w-full text-xs tabular-nums">
          <tbody>
            {data
              .filter((d) => value(d) > 0)
              .map((d) => (
                <tr key={d.date} className="border-t border-line">
                  <td className="py-1">{day(d.date)}</td>
                  <td className="py-1 text-right">{tooltip(d)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </section>
  );
}

/** Magnitude by category: horizontal bars, one hue, value at the tip, largest first. */
function CategoryBars({ counts }: { counts: Record<string, number> }) {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...rows.map((r) => r[1]));
  return (
    <section className="card flex flex-col gap-3 p-5">
      <div>
        <h2 className="text-sm font-extrabold tracking-tight">Incidents by category</h2>
        <p className="text-xs text-muted">What kind of failures the agent diagnosed</p>
      </div>
      {rows.length === 0 ? (
        <p className="py-6 text-center text-xs text-muted">No incidents in this period.</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {rows.map(([category, n]) => (
            <li key={category} className="grid grid-cols-[8rem_1fr] items-center gap-3 text-xs" title={`${n} incident(s)`}>
              <span className="truncate text-muted">{CATEGORY_LABELS[category] ?? category}</span>
              <span className="flex items-center gap-2">
                <span
                  className="h-3 rounded-r-[4px]"
                  style={{ width: `${(n / max) * 85}%`, minWidth: 2, background: "var(--ink)" }}
                />
                <span className="tabular-nums">{n}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function FlakyTable({ tests }: { tests: FlakyTest[] }) {
  return (
    <section className="card flex flex-col gap-3 p-5">
      <div>
        <h2 className="text-sm font-extrabold tracking-tight">Flaky tests</h2>
        <p className="text-xs text-muted">
          Tests that failed and then passed on a re-run of the same commit. Score = share of their failing commits
          that later passed.
        </p>
      </div>
      {tests.length === 0 ? (
        <p className="py-4 text-center text-xs text-muted">
          None detected. A test shows up here after a failed run passes when re-run on the same commit.
        </p>
      ) : (
        <ul className="flex flex-col divide-y divide-line">
          {tests.map((t) => (
            <li key={`${t.repository_id}:${t.test_name}`} className="flex flex-col gap-1 py-2.5">
              <div className="flex flex-wrap items-baseline gap-2">
                <code className="font-mono text-xs break-all">{t.test_name}</code>
                <span className="chip border border-line text-[11px] tabular-nums">score {t.score.toFixed(2)}</span>
                <span className="ml-auto text-[11px] text-muted">
                  {t.repo} · {t.workflow_name} · failed on {t.failures} commit(s), passed on re-run on {t.flips}
                </span>
              </div>
              <p className="text-[11px] text-muted">{t.quarantine}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function MetricsView() {
  const [days, setDays] = useState<number>(30);
  const [repoId, setRepoId] = useState<string>("");
  const [repos, setRepos] = useState<Repository[]>([]);
  const [m, setM] = useState<Metrics | null>(null);
  const [flaky, setFlaky] = useState<FlakyTest[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    Promise.all([api.metrics(days, repoId || undefined), api.flakyTests(days, repoId || undefined)])
      .then(([metrics, tests]) => {
        setM(metrics);
        setFlaky(tests);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [days, repoId]);
  useEffect(load, [load]);
  useEffect(() => {
    api.repos().then(setRepos).catch(() => {});
  }, []);
  useLiveEvents((e) => {
    if (e.type === "incident.created" || e.type === "incident.updated") load();
  });

  return (
    <div className="flex flex-col gap-4">
      <div data-enter className="flex flex-wrap items-center gap-2">
        <div className="glass-rail flex rounded-full p-1" role="radiogroup" aria-label="Period">
          {RANGES.map((r) => (
            <button
              key={r}
              role="radio"
              aria-checked={days === r}
              onClick={() => setDays(r)}
              className={`rounded-full px-3 py-1 text-xs font-semibold transition ${days === r ? "bg-primary text-primary-ink" : "text-muted hover:text-ink"}`}
            >
              {r} days
            </button>
          ))}
        </div>
        <select
          aria-label="Repository"
          value={repoId}
          onChange={(e) => setRepoId(e.target.value)}
          className="field min-h-0 rounded-full py-1.5 text-xs"
        >
          <option value="">All repositories</option>
          {repos.map((r) => (
            <option key={r.id} value={r.id}>
              {r.full_name}
            </option>
          ))}
        </select>
      </div>

      {error && <p className="text-sm text-coral">Could not load metrics: {error}</p>}
      {!m ? (
        <p className="py-10 text-center text-sm text-muted">Loading metrics…</p>
      ) : (
        <>
          <div data-enter className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
            <Stat
              label="Failure rate"
              value={pct(m.runs.failure_rate)}
              detail={`${m.runs.failed} of ${m.runs.total} recorded runs failed`}
            />
            <Stat
              label="Mean time to recovery"
              value={duration(m.mttr_hours.median)}
              detail={`median over ${m.mttr_hours.resolved} resolved incident(s)`}
            />
            <Stat
              label="Patch acceptance"
              value={pct(m.reviews.acceptance_rate)}
              detail={`${m.reviews.approved} approved · ${m.reviews.rejected} rejected`}
            />
            <Stat
              label="Validation pass rate"
              value={pct(m.validation.pass_rate)}
              detail={`${m.validation.verified} verified · ${m.validation.failed} still failing`}
            />
            <Stat
              label="LLM tokens"
              value={compact(m.tokens.total)}
              detail={m.tokens.per_incident ? `≈ ${compact(m.tokens.per_incident)} per incident` : "no analyses yet"}
            />
            <Stat label="Flaky tests" value={String(m.flaky_tests)} detail="passed on re-run of a failed commit" />
          </div>

          <div data-enter className="grid gap-4 lg:grid-cols-2">
            <ColumnChart
              title="Failed runs per day"
              subtitle="Runs are counted from webhooks; green runs are recorded from Phase 5 on"
              data={m.daily}
              value={(d) => d.failures}
              tooltip={(d) => `${d.failures} failed of ${d.runs} run(s)`}
            />
            <ColumnChart
              title="LLM tokens per day"
              subtitle="Analyses and regenerations, all repositories in scope"
              data={m.daily}
              value={(d) => d.tokens}
              format={compact}
              tooltip={(d) => `${d.tokens.toLocaleString()} tokens`}
            />
          </div>

          <div data-enter className="grid gap-4 lg:grid-cols-2">
            <CategoryBars counts={m.incidents.by_category} />
            <section className="card flex flex-col gap-3 p-5">
              <div>
                <h2 className="text-sm font-extrabold tracking-tight">Recurring failures</h2>
                <p className="text-xs text-muted">The same error, seen in more than one run</p>
              </div>
              {m.recurring.length === 0 ? (
                <p className="py-6 text-center text-xs text-muted">No error repeated in this period.</p>
              ) : (
                <ul className="flex flex-col divide-y divide-line">
                  {m.recurring.map((r) => (
                    <li key={r.fingerprint} className="flex items-start gap-3 py-2">
                      <span className="w-10 shrink-0 text-right text-sm font-semibold tabular-nums">×{r.failures}</span>
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-mono text-xs" title={r.error}>
                          {r.error || "(no error line)"}
                        </p>
                        <p className="text-[11px] text-muted">
                          {r.repo} · {r.incidents} incident(s)
                        </p>
                      </div>
                      {r.latest_incident_id && (
                        <Link href={`/incidents/${r.latest_incident_id}`} className="link shrink-0 text-xs">
                          Open →
                        </Link>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {Object.keys(m.incidents.by_outcome).length > 0 && (
                <p className="border-t border-line pt-2 text-[11px] text-muted">
                  Outcomes:{" "}
                  {Object.entries(m.incidents.by_outcome)
                    .map(([k, v]) => `${OUTCOME_LABELS[k] ?? k} ${v}`)
                    .join(" · ")}
                </p>
              )}
            </section>
          </div>

          <div data-enter>
            <FlakyTable tests={flaky} />
          </div>
        </>
      )}
    </div>
  );
}
