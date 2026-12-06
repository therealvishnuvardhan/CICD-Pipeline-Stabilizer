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
    <form data-enter onSubmit={submit} className="card flex flex-col gap-2.5 p-5">
      <label htmlFor="run-url" className="px-1 text-sm font-extrabold tracking-tight">
        Analyse a failed run by URL
      </label>
      <div className="pill-field">
        <input
          id="run-url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://github.com/owner/repo/actions/runs/123456789"
          className="font-mono"
        />
        <button disabled={busy || !url} className="btn btn-primary min-h-[34px]">
          {busy ? "Queuing…" : "Analyse"}
        </button>
      </div>
      {message && <p className={`text-xs ${message.ok ? "text-teal" : "text-coral"}`}>{message.text}</p>}
    </form>
  );
}
