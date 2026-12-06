"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CategoryBadge, StatusBadge } from "@/components/badges";
import { api, type IncidentSummary, type Repository } from "@/lib/api";
import { CATEGORY_LABELS, STATUS_LABELS, timeAgo } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

type Filters = { status: string; category: string; repo_id: string };

export function IncidentList({ compact = false, limit = 50 }: { compact?: boolean; limit?: number }) {
  const [filters, setFilters] = useState<Filters>({ status: "", category: "", repo_id: "" });
  const [items, setItems] = useState<IncidentSummary[] | null>(null);
  const [total, setTotal] = useState(0);
  const [repos, setRepos] = useState<Repository[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(0); // set after data loads: Date.now() is not allowed during prerender

  const load = useCallback(() => {
    const params: Record<string, string> = { limit: String(limit) };
    for (const [k, v] of Object.entries(filters)) if (v) params[k] = v;
    api
      .incidents(params)
      .then((page) => {
        setItems(page.items);
        setTotal(page.total);
        setError(null);
        setNow(Date.now());
      })
      .catch((e: Error) => setError(e.message));
  }, [filters, limit]);

  useEffect(load, [load]);
  useEffect(() => {
    if (!compact)
      api
        .repos()
        .then(setRepos)
        .catch(() => {});
  }, [compact]);
  useLiveEvents((e) => {
    if (e.type.startsWith("incident.")) load();
  });

  const select = (key: keyof Filters, options: [string, string][], label: string) => (
    <select
      aria-label={label}
      value={filters[key]}
      onChange={(e) => setFilters((f) => ({ ...f, [key]: e.target.value }))}
      className="field min-h-9 rounded-full border-rim py-1 text-xs font-semibold"
    >
      <option value="">{label}: all</option>
      {options.map(([v, l]) => (
        <option key={v} value={v}>
          {l}
        </option>
      ))}
    </select>
  );

  return (
    <div className="flex flex-col gap-3">
      {!compact && (
        <div data-enter className="glass-rail flex flex-wrap items-center gap-2 rounded-full p-1.5">
          {select("status", Object.entries(STATUS_LABELS), "Status")}
          {select("category", Object.entries(CATEGORY_LABELS), "Category")}
          {select(
            "repo_id",
            repos.map((r) => [r.id, r.full_name]),
            "Repository",
          )}
          <span className="ml-auto text-xs text-muted">
            {total} incident{total === 1 ? "" : "s"}
          </span>
        </div>
      )}
      {error && <p className="text-sm text-coral">Could not load incidents: {error}</p>}
      {items === null && !error && <p className="text-sm text-muted">Loading…</p>}
      {items?.length === 0 && (
        <div className="card p-10 text-center text-sm text-muted">
          No incidents yet. Connect a repository, or analyse a failed run by URL.
        </div>
      )}
      {items && items.length > 0 && (
        <ul className="flex flex-col gap-2.5">
          {items.map((i) => (
            <li key={i.id}>
              <Link href={`/incidents/${i.id}`} className="card glass-hover flex flex-col gap-2 px-4 py-3.5">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={i.status} />
                  <CategoryBadge category={i.category} confidence={i.confidence} />
                  <span className="text-xs text-muted">{i.repository.full_name}</span>
                  {i.occurrences > 1 && <span className="text-xs text-muted">· seen {i.occurrences}×</span>}
                  <span className="ml-auto text-xs text-muted">{timeAgo(i.last_seen_at, now)}</span>
                </div>
                <p className="truncate text-sm font-bold">{i.summary ?? "(no summary)"}</p>
                {i.latest_failure && !compact && (
                  <p className="text-xs text-muted">
                    {i.latest_failure.run.workflow_name} › {i.latest_failure.job_name}
                    {i.latest_failure.step_name ? ` › ${i.latest_failure.step_name}` : ""} ·{" "}
                    {i.latest_failure.run.branch} ·{" "}
                    <span className="font-mono">{i.latest_failure.run.commit_sha.slice(0, 7)}</span>
                  </p>
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
