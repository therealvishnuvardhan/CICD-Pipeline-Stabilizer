"use client";

import { useEffect, useState } from "react";
import { API_URL, api, type ReadyResponse } from "@/lib/api";

type State = { kind: "loading" } | { kind: "ok"; data: ReadyResponse } | { kind: "unreachable" };

const SERVICES = ["api", "database", "redis"] as const;

export function SystemStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    const load = () =>
      api
        .ready(controller.signal)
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
    <section data-enter className="card glass-hover p-5">
      <h2 className="text-sm font-extrabold tracking-tight">System status</h2>
      <p className="mt-1 text-xs text-muted">Backend: {API_URL}</p>
      <ul className="mt-3 flex flex-col gap-2">
        {SERVICES.map((s) => {
          const status = statusOf(s);
          const color = status === "ok" ? "bg-teal" : status === "checking" ? "bg-muted" : "bg-coral";
          return (
            <li
              key={s}
              className="flex min-h-11 items-center gap-2.5 rounded-xl border border-line bg-inner px-3.5 text-sm"
            >
              <span
                className={`size-2 rounded-full ${color} ${status === "ok" ? "shadow-[0_0_0_3px_color-mix(in_srgb,var(--teal)_20%,transparent)]" : ""}`}
                aria-hidden
              />
              <span className="capitalize">{s}</span>
              <span className="ml-auto text-xs text-muted">{status}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
