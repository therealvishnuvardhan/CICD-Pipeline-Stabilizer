"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api, ApiError, type RepoSettings } from "@/lib/api";

const RISKS: { value: RepoSettings["max_risk"]; label: string; hint: string }[] = [
  { value: "low", label: "Low only", hint: "Small, contained fixes" },
  { value: "medium", label: "Up to medium", hint: "Wider code changes" },
  { value: "high", label: "Any", hint: "Also CI, Docker and deploy files" },
];

const lines = (text: string) =>
  text
    .split(/[\n,]/)
    .map((s) => s.trim())
    .filter(Boolean);

function Field({ label, hint, children }: { label: string; hint: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs font-semibold">{label}</span>
      {children}
      <span className="text-[11px] text-muted">{hint}</span>
    </label>
  );
}

/** Per-repository policy: which branches and workflows to watch, the riskiest patch allowed, and a daily LLM budget. */
export function RepoSettingsDialog({ repoId, name, close }: { repoId: string; name: string; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const title = useId();
  const [settings, setSettings] = useState<RepoSettings | null>(null);
  const [branches, setBranches] = useState("");
  const [workflows, setWorkflows] = useState("");
  const [used, setUsed] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    ref.current?.showModal();
    api
      .repoSettings(repoId)
      .then((r) => {
        setSettings(r.settings);
        setBranches(r.settings.watched_branches.join("\n"));
        setWorkflows(r.settings.ignored_workflows.join("\n"));
        setUsed(r.tokens_today);
      })
      .catch((e: Error) => setError(e.message));
  }, [repoId]);

  const save = async () => {
    if (!settings) return;
    setBusy(true);
    setError(null);
    try {
      await api.saveRepoSettings(repoId, {
        ...settings,
        watched_branches: lines(branches),
        ignored_workflows: lines(workflows),
      });
      ref.current?.close();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={ref}
      aria-labelledby={title}
      onClose={() => setTimeout(close, 320)}
      onClick={(e) => {
        if (e.target === e.currentTarget) e.currentTarget.close();
      }}
      className="glass-dialog m-auto mt-[8vh] w-full max-w-[min(calc(100%-26px),560px)] rounded-[24px] p-0 text-ink"
    >
      <section className="flex flex-col gap-4 p-5">
        <header className="flex items-start justify-between gap-3">
          <div>
            <h2 id={title} className="text-sm font-extrabold tracking-tight">
              Repository policy
            </h2>
            <p className="font-mono text-xs text-muted">{name}</p>
          </div>
          <button
            type="button"
            onClick={() => ref.current?.close()}
            aria-label="Close"
            className="rounded-full p-1.5 text-muted hover:bg-inner hover:text-ink"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </header>

        {!settings ? (
          <p className="py-6 text-center text-sm text-muted">{error ?? "Loading…"}</p>
        ) : (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Watched branches" hint="One per line, globs allowed (release/*). Empty: every branch.">
                <textarea
                  value={branches}
                  onChange={(e) => setBranches(e.target.value)}
                  rows={3}
                  placeholder="main"
                  className="field min-h-0 resize-y font-mono text-xs"
                />
              </Field>
              <Field label="Ignored workflows" hint="Workflow names or file paths, one per line.">
                <textarea
                  value={workflows}
                  onChange={(e) => setWorkflows(e.target.value)}
                  rows={3}
                  placeholder="Deploy docs"
                  className="field min-h-0 resize-y font-mono text-xs"
                />
              </Field>
            </div>

            <fieldset className="flex flex-col gap-1.5">
              <legend className="mb-1.5 text-xs font-semibold">Riskiest patch that can become a pull request</legend>
              <div className="grid grid-cols-3 gap-2">
                {RISKS.map((r) => (
                  <label
                    key={r.value}
                    className={`flex cursor-pointer flex-col rounded-xl border p-2.5 text-xs transition ${settings.max_risk === r.value ? "border-ink bg-inner" : "border-line hover:border-rim"}`}
                  >
                    <input
                      type="radio"
                      name="max_risk"
                      value={r.value}
                      checked={settings.max_risk === r.value}
                      onChange={() => setSettings({ ...settings, max_risk: r.value })}
                      className="sr-only"
                    />
                    <span className="font-semibold">{r.label}</span>
                    <span className="text-[11px] text-muted">{r.hint}</span>
                  </label>
                ))}
              </div>
              <span className="text-[11px] text-muted">
                Riskier patches are still proposed with their diagnosis, but can only be applied by hand.
              </span>
            </fieldset>

            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Daily LLM token budget"
                hint={`0 = no limit. Used today: ${used.toLocaleString()} tokens. Resets at midnight UTC.`}
              >
                <input
                  type="number"
                  min={0}
                  step={10000}
                  value={settings.daily_token_budget}
                  onChange={(e) =>
                    setSettings({ ...settings, daily_token_budget: Math.max(0, Number(e.target.value) || 0) })
                  }
                  className="field font-mono text-xs"
                />
              </Field>
              <Field label="Analyse new incidents" hint="Default follows AUTO_ANALYZE in .env.">
                <select
                  value={settings.auto_analyze === null ? "default" : settings.auto_analyze ? "on" : "off"}
                  onChange={(e) =>
                    setSettings({
                      ...settings,
                      auto_analyze: e.target.value === "default" ? null : e.target.value === "on",
                    })
                  }
                  className="field text-xs"
                >
                  <option value="default">Server default</option>
                  <option value="on">Automatically</option>
                  <option value="off">Only when I ask</option>
                </select>
              </Field>
            </div>

            {error && <p className="text-sm text-coral">{error}</p>}
            <div className="flex justify-end gap-2 border-t border-line pt-3">
              <button type="button" onClick={() => ref.current?.close()} className="btn btn-sm">
                Cancel
              </button>
              <button type="button" onClick={save} disabled={busy} className="btn btn-primary btn-sm">
                {busy ? "Saving…" : "Save policy"}
              </button>
            </div>
          </>
        )}
      </section>
    </dialog>
  );
}
