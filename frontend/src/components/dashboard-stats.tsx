"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Stats } from "@/lib/api";
import { CATEGORY_LABELS } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

export function DashboardStats() {
  const [stats, setStats] = useState<Stats | null>(null);
  const load = useCallback(() => {
    api.stats().then(setStats).catch(() => {});
  }, []);
  useEffect(load, [load]);
  useLiveEvents((e) => {
    if (e.type.startsWith("incident.")) load();
  });

  const tiles = [
    { label: "Open incidents", value: stats?.open_incidents },
    { label: "Awaiting review", value: stats?.awaiting_review },
    { label: "Total incidents", value: stats?.total_incidents },
    { label: "Repositories", value: stats?.repositories },
  ];
  const categories = Object.entries(stats?.by_category ?? {}).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...categories.map(([, n]) => n));

  return (
    <>
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {tiles.map((t) => (
          <div key={t.label} className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
            <p className="text-xs text-slate-500">{t.label}</p>
            <p className="mt-2 text-2xl font-semibold tabular-nums">{t.value ?? "–"}</p>
          </div>
        ))}
      </section>
      {categories.length > 0 && (
        <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
          <h2 className="text-sm font-semibold">Open incidents by category</h2>
          <ul className="mt-4 flex flex-col gap-2">
            {categories.map(([cat, n]) => (
              <li key={cat} className="grid grid-cols-[10rem_1fr_2rem] items-center gap-3 text-sm">
                <span className="text-slate-600 dark:text-slate-400">{CATEGORY_LABELS[cat] ?? cat}</span>
                <span className="h-2 rounded-full bg-slate-100 dark:bg-slate-800">
                  <span className="block h-2 rounded-full bg-slate-700 dark:bg-slate-300" style={{ width: `${(n / max) * 100}%` }} />
                </span>
                <span className="text-right tabular-nums">{n}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
