"use client";

import { useEffect, useState } from "react";
import { api, type SettingsView as View } from "@/lib/api";

function Row({ label, value, ok }: { label: string; value: React.ReactNode; ok?: boolean }) {
  return (
    <div className="flex justify-between gap-4 py-1.5 text-sm">
      <span className="text-slate-500">{label}</span>
      <span className={ok === false ? "text-amber-600" : ok ? "text-emerald-600" : ""}>{value}</span>
    </div>
  );
}

function Card({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 p-5 dark:border-slate-800">
      <h2 className="mb-2 text-sm font-semibold">{title}</h2>
      <div className="divide-y divide-slate-100 dark:divide-slate-900">{children}</div>
    </section>
  );
}

export function SettingsView() {
  const [s, setS] = useState<View | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .settings()
      .then(setS)
      .catch((e: Error) => setError(e.message));
  }, []);

  if (error) return <p className="text-sm text-rose-600">Could not load settings: {error}</p>;
  if (!s) return <p className="text-sm text-slate-500">Loading…</p>;

  return (
    <div className="grid max-w-4xl gap-4 md:grid-cols-2">
      <Card title="AI model">
        <Row label="Provider" value={s.llm.provider} />
        <Row label="API key" value={s.llm.configured ? "set" : "missing: set GEMINI_API_KEY"} ok={s.llm.configured} />
        <Row label="Fast model" value={<code>{s.llm.model_fast}</code>} />
        <Row label="Patch model" value={<code>{s.llm.model_smart}</code>} />
        <Row label="Rate limit" value={`${s.llm.requests_per_minute} requests / min`} />
        <Row label="Analyse new incidents" value={s.llm.auto_analyze ? "automatically" : "on request"} />
      </Card>
      <Card title="GitHub">
        <Row
          label="Access"
          value={s.github.mode === "app" ? "GitHub App" : s.github.mode === "token" ? "personal access token" : "missing: set GITHUB_TOKEN"}
          ok={s.github.mode !== null}
        />
        <Row label="Webhook secret" value={s.github.webhook_secret_set ? "set" : "missing"} ok={s.github.webhook_secret_set} />
        <Row
          label="Polling fallback"
          value={s.github.poll_interval_seconds > 0 ? `every ${Math.round(s.github.poll_interval_seconds / 60)} min` : "off"}
        />
        <Row label="PR label" value={<code>{s.github.pr_label}</code>} />
      </Card>
      <Card title="Patch policy">
        <Row label="Max files per patch" value={s.patch_policy.max_files} />
        <Row label="Max changed lines" value={s.patch_policy.max_changed_lines} />
        <Row label="Attempts to write a patch that applies" value={s.patch_policy.max_attempts} />
        <Row label="Max repository reads per analysis" value={s.patch_policy.max_tool_calls} />
      </Card>
      <Card title="Access & notifications">
        <Row
          label="GitHub sign-in"
          value={s.sign_in.enabled ? `on · ${s.sign_in.allowed_users} allowed user(s)` : "off (local mode)"}
          ok={s.sign_in.enabled ? s.sign_in.allowed_users > 0 : undefined}
        />
        <Row label="Slack / Discord" value={s.notifications.configured ? "configured" : "off"} />
      </Card>
      <p className="text-xs text-slate-500 md:col-span-2">
        Settings are read from <code>.env</code>. Change them there and restart the stack with{" "}
        <code>docker compose up -d</code>. Secret values are never shown here.
      </p>
    </div>
  );
}
