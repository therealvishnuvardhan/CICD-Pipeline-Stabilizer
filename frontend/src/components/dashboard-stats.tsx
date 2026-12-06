"use client";

import { gsap } from "gsap";
import { Clock3, FolderGit2, ListChecks, Siren, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Stats } from "@/lib/api";
import { CATEGORY_LABELS } from "@/lib/format";
import { useLiveEvents } from "@/lib/use-live-events";

/** A number that counts up to its new value. */
function Counter({ value }: { value: number | undefined }) {
  const ref = useRef<HTMLSpanElement>(null);
  const shown = useRef(0);
  useEffect(() => {
    const el = ref.current;
    if (!el || value === undefined) return;
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
      el.textContent = String(value);
      shown.current = value;
      return;
    }
    const counter = { v: shown.current };
    const tween = gsap.to(counter, {
      v: value,
      duration: 0.75,
      ease: "power3.out",
      onUpdate: () => {
        el.textContent = String(Math.round(counter.v));
      },
    });
    shown.current = value;
    return () => {
      tween.kill();
    };
  }, [value]);
  return (
    <>
      <span ref={ref} aria-hidden="true">
        {value === undefined ? "–" : 0}
      </span>
      <span className="sr-only">{value ?? "loading"}</span>
    </>
  );
}

type Tile = { label: string; value?: number; icon: LucideIcon; detail: string; teal?: boolean };

export function DashboardStats() {
  const [stats, setStats] = useState<Stats | null>(null);
  const load = useCallback(() => {
    api
      .stats()
      .then(setStats)
      .catch(() => {});
  }, []);
  useEffect(load, [load]);
  useLiveEvents((e) => {
    if (e.type.startsWith("incident.")) load();
  });

  const tiles: Tile[] = [
    {
      label: "Awaiting review",
      value: stats?.awaiting_review,
      icon: ListChecks,
      detail: "patches ready for you",
      teal: true,
    },
    { label: "Open incidents", value: stats?.open_incidents, icon: Siren, detail: "not yet resolved" },
    { label: "Total incidents", value: stats?.total_incidents, icon: Clock3, detail: "since you started" },
    { label: "Repositories", value: stats?.repositories, icon: FolderGit2, detail: "connected" },
  ];
  const categories = Object.entries(stats?.by_category ?? {}).sort((a, b) => b[1] - a[1]);
  const max = Math.max(1, ...categories.map(([, n]) => n));

  return (
    <>
      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(({ label, value, icon: Icon, detail, teal }) => (
          <article
            key={label}
            data-enter
            className={`glass-hover flex min-h-[118px] flex-col justify-between px-4 py-3.5 ${teal ? "card-teal" : "card"}`}
          >
            <div className="flex items-center justify-between text-[11px] font-bold">
              <span>{label}</span>
              <span className={`grid size-7 place-items-center rounded-[10px] ${teal ? "bg-white/15" : "bg-inner"}`}>
                <Icon className="size-3.5" aria-hidden="true" />
              </span>
            </div>
            <strong className="mt-1 block text-[clamp(24px,2.4vw,36px)] leading-none font-extrabold tracking-[-0.05em]">
              <Counter value={value} />
            </strong>
            <span className={`text-[10px] font-semibold ${teal ? "text-white/80" : "text-muted"}`}>{detail}</span>
          </article>
        ))}
      </section>
      {categories.length > 0 && (
        <section data-enter className="card p-4">
          <h2 className="text-sm font-extrabold tracking-tight">Open incidents by category</h2>
          <ul className="mt-3 flex flex-col gap-2">
            {categories.map(([cat, n]) => (
              <li key={cat} className="grid grid-cols-[9rem_1fr_2rem] items-center gap-3 text-xs">
                <span className="text-muted">{CATEGORY_LABELS[cat] ?? cat}</span>
                <span className="h-2 overflow-hidden rounded-full bg-track">
                  <span
                    className="block h-2 origin-left rounded-full bg-teal transition-[width] duration-700"
                    style={{ width: `${(n / max) * 100}%` }}
                  />
                </span>
                <span className="text-right font-bold">{n}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
