"use client";

import { useState } from "react";
import { api } from "@/lib/api";

export function AnalyzeUrlForm() {
  const [url, setUrl] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      const res = await api.analyzeUrl(url);
      setMessage({ ok: true, text: `Queued run ${res.run_id} of ${res.repo}. It will appear below shortly.` });
      setUrl("");
    } catch (err) {
      setMessage({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-2 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
      <label htmlFor="run-url" className="text-sm font-medium">
        Analyse a failed run by URL
      </label>
      <div className="flex gap-2">
        <input
          id="run-url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://github.com/owner/repo/actions/runs/123456789"
          className="flex-1 rounded-md border border-slate-300 bg-transparent px-3 py-1.5 font-mono text-sm dark:border-slate-700"
        />
        <button
          disabled={busy || !url}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900"
        >
          {busy ? "Queuing…" : "Analyse"}
        </button>
      </div>
      {message && <p className={`text-xs ${message.ok ? "text-emerald-600" : "text-rose-600"}`}>{message.text}</p>}
    </form>
  );
}
