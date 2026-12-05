"use client";

import { useEffect, useState } from "react";
import { API_URL, getReady, type ReadyResponse } from "@/lib/api";

type State = { kind: "loading" } | { kind: "ok"; data: ReadyResponse } | { kind: "unreachable" };

const SERVICES = ["api", "database", "redis"] as const;

export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      getReady(controller.signal)
        .then((data) => setState({ kind: "ok", data }))
        .catch((err: unknown) => {
          if (!(err instanceof DOMException && err.name === "AbortError")) setState({ kind: "unreachable" });
        });
    load();
    const timer = setInterval(load, 10_000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);

  const statusOf = (service: (typeof SERVICES)[number]): string => {
    if (state.kind === "loading") return "checking";
    if (state.kind === "unreachable") return service === "api" ? "unreachable" : "unknown";
    return service === "api" ? "ok" : (state.data.checks[service] ?? "unknown");
  };

  return (
    <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
      <h2 className="text-sm font-semibold">System status</h2>
      <p className="mt-1 text-xs text-slate-500">Backend: {API_URL}</p>
      <ul className="mt-4 grid gap-2 sm:grid-cols-3">
        {SERVICES.map((s) => {
          const status = statusOf(s);
          const color =
            status === "ok" ? "bg-emerald-500" : status === "checking" ? "bg-slate-400" : "bg-rose-500";
          return (
            <li key={s} className="flex items-center gap-2 rounded-lg bg-slate-50 px-3 py-2 text-sm dark:bg-slate-900">
              <span className={`h-2 w-2 rounded-full ${color}`} aria-hidden />
              <span className="capitalize">{s}</span>
              <span className="ml-auto text-xs text-slate-500">{status}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
