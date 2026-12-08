"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CategoryBadge } from "@/components/badges";
import { api, type Related } from "@/lib/api";
import { timeAgo } from "@/lib/format";

const MEMORY_OUTCOME: Record<string, [string, string]> = {
  merged: ["fix merged", "text-teal"],
  approved: ["fix approved", "text-teal"],
  rejected: ["fix rejected", "text-coral"],
  closed: ["PR closed", "text-muted"],
  proposed: ["fix proposed", "text-muted"],
  recommended: ["recommendation", "text-muted"],
};

/** Earlier incidents with the same error (recurring) and similar ones from the agent's memory. */
export function RelatedIncidents({ incidentId, refreshKey }: { incidentId: string; refreshKey: string }) {
  const [related, setRelated] = useState<Related | null>(null);
  const [now, setNow] = useState(0);
  useEffect(() => {
    api
      .related(incidentId)
      .then((r) => {
        setRelated(r);
        setNow(Date.now());
      })
      .catch(() => setRelated(null));
  }, [incidentId, refreshKey]);

  if (!related || (related.recurring.length === 0 && related.similar.length === 0)) return null;
  return (
    <section data-enter className="card flex flex-col gap-4 p-5">
      {related.recurring.length > 0 && (
        <div className="flex flex-col gap-2">
          <h2 className="text-sm font-extrabold tracking-tight">
            Recurring <span className="font-normal text-muted">· the same error {related.recurring.length} time(s) before</span>
          </h2>
          <ul className="flex flex-col divide-y divide-line">
            {related.recurring.map((r) => (
              <li key={r.id} className="flex items-center gap-3 py-2 text-xs">
                <CategoryBadge category={r.category} />
                <Link href={`/incidents/${r.id}`} className="link min-w-0 flex-1 truncate">
                  {r.summary ?? r.id}
                </Link>
                <span className="shrink-0 text-muted">
                  {(r.outcome ?? r.status).replaceAll("_", " ")} · {timeAgo(r.created_at, now)}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {related.similar.length > 0 && (
        <div className="flex flex-col gap-2">
          <h2 className="text-sm font-extrabold tracking-tight">
            Similar past incidents <span className="font-normal text-muted">· from the agent&apos;s memory</span>
          </h2>
          <ul className="flex flex-col divide-y divide-line">
            {related.similar.map((s) => {
              const [label, tone] = MEMORY_OUTCOME[s.outcome] ?? [s.outcome, "text-muted"];
              return (
                <li key={s.incident_id} className="flex flex-col gap-1 py-2.5 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="chip border border-line font-mono tabular-nums">{Math.round(s.score * 100)}%</span>
                    <CategoryBadge category={s.category} />
                    <Link href={`/incidents/${s.incident_id}`} className="link">
                      {s.repo}
                    </Link>
                    <span className={tone}>{label}</span>
                    <span className="ml-auto text-muted">{timeAgo(s.created_at, now)}</span>
                  </div>
                  {s.root_cause && <p className="text-muted">{s.root_cause}</p>}
                  {s.fix_summary && (
                    <p>
                      <span className="text-muted">Fix: </span>
                      {s.fix_summary}
                      {s.files.length > 0 && <span className="font-mono text-muted"> ({s.files.join(", ")})</span>}
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}
