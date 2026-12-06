"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type Repository } from "@/lib/api";

export function RepositoryManager() {
  const [repos, setRepos] = useState<Repository[] | null>(null);
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api.repos().then(setRepos).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const connect = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.connectRepo(value);
      setValue("");
      load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggle = async (repo: Repository) => {
    try {
      await api.updateRepo(repo.id, { enabled: !repo.enabled });
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      <form onSubmit={connect} className="flex flex-col gap-2 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
        <label htmlFor="repo" className="text-sm font-medium">
          Connect a GitHub repository
        </label>
        <div className="flex gap-2">
          <input
            id="repo"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="owner/repo or https://github.com/owner/repo"
            className="flex-1 rounded-md border border-slate-300 bg-transparent px-3 py-1.5 font-mono text-sm dark:border-slate-700"
          />
          <button
            disabled={busy || !value}
            className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-slate-100 dark:text-slate-900"
          >
            {busy ? "Connecting…" : "Connect"}
          </button>
        </div>
        <p className="text-xs text-slate-500">
          Uses GITHUB_TOKEN (or the GitHub App) to read runs and logs. Connected repos are polled every few
          minutes as a fallback; add a webhook for instant detection (see README).
        </p>
        {error && <p className="text-xs text-rose-600">{error}</p>}
      </form>

      {repos?.length === 0 && <p className="text-sm text-slate-500">No repositories connected yet.</p>}
      {repos && repos.length > 0 && (
        <table className="w-full overflow-hidden rounded-xl border border-slate-200 text-sm dark:border-slate-800">
          <thead className="bg-slate-50 text-left text-xs text-slate-500 dark:bg-slate-900">
            <tr>
              <th className="px-4 py-2 font-medium">Repository</th>
              <th className="px-4 py-2 font-medium">Default branch</th>
              <th className="px-4 py-2 font-medium">Open incidents</th>
              <th className="px-4 py-2 font-medium">Access</th>
              <th className="px-4 py-2 font-medium">Watching</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {repos.map((r) => (
              <tr key={r.id}>
                <td className="px-4 py-2">
                  <a href={`https://github.com/${r.full_name}`} target="_blank" rel="noreferrer" className="font-mono hover:underline">
                    {r.full_name}
                  </a>
                </td>
                <td className="px-4 py-2 font-mono text-xs">{r.default_branch}</td>
                <td className="px-4 py-2">{r.open_incidents}</td>
                <td className="px-4 py-2 text-xs text-slate-500">{r.installation_id ? "GitHub App" : "Token"}</td>
                <td className="px-4 py-2">
                  <button
                    onClick={() => toggle(r)}
                    role="switch"
                    aria-checked={r.enabled}
                    aria-label={`Watch ${r.full_name}`}
                    className={`relative h-5 w-9 rounded-full transition-colors ${r.enabled ? "bg-emerald-500" : "bg-slate-300 dark:bg-slate-700"}`}
                  >
                    <span
                      className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${r.enabled ? "left-4.5" : "left-0.5"}`}
                    />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
