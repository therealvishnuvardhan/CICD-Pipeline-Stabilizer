"use client";

import {
  Activity,
  ArrowUpRight,
  Eye,
  FolderGit2,
  GitBranch,
  Link as LinkIcon,
  Lock,
  Search,
  Siren,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { RepoSettingsDialog } from "@/components/repo-settings-dialog";
import { api, type GitHubRepo, type Repository } from "@/lib/api";
import { timeAgo } from "@/lib/format";

type Filter = "all" | "watched" | "unwatched";

const RUN_URL = /\/actions\/runs\/\d+/;

/** Has a CI pipeline, or we couldn't tell (then it stays visible rather than silently disappearing). */
const hasCi = (r: GitHubRepo) => r.workflows == null || r.workflows.length > 0;
const PAGE = 12;

const LANGUAGE_COLORS: Record<string, string> = {
  Python: "#3572A5",
  TypeScript: "#3178c6",
  JavaScript: "#e3b341",
  Java: "#b07219",
  Go: "#00ADD8",
  Rust: "#dea584",
  "C++": "#f34b7d",
  C: "#8a8a8a",
  "C#": "#178600",
  HTML: "#e34c26",
  CSS: "#663399",
  Shell: "#89e051",
  Kotlin: "#A97BFF",
  Dart: "#00B4AB",
  "Jupyter Notebook": "#DA5B0B",
  Ruby: "#cc342d",
  PHP: "#4F5D95",
  Swift: "#F05138",
};

/** Paste a repository link (connects it) or a failed-run link (analyses that run). */
export function PasteLink({ onDone }: { onDone?: () => void }) {
  const [value, setValue] = useState("");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const isRun = RUN_URL.test(value);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      if (isRun) {
        const res = await api.analyzeUrl(value.trim());
        setMessage({ ok: true, text: `Queued run ${res.run_id} of ${res.repo}. It appears under Incidents shortly.` });
      } else {
        const repo = await api.connectRepo(value.trim());
        setMessage({ ok: true, text: `Now watching ${repo.full_name}.` });
      }
      setValue("");
      onDone?.();
    } catch (err) {
      setMessage({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form data-enter onSubmit={submit} className="card flex flex-col gap-3 p-5">
      <div className="flex items-center gap-3">
        <span className="icon-tile">
          <LinkIcon className="size-4" aria-hidden="true" />
        </span>
        <div>
          <label htmlFor="paste-link" className="block text-sm font-extrabold tracking-tight">
            Paste a link
          </label>
          <p className="text-xs text-muted">A repository to watch, or a failed run to analyse right away.</p>
        </div>
      </div>
      <div className="pill-field">
        <input
          id="paste-link"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder="github.com/owner/repo  ·  …/actions/runs/123456789"
          className="font-mono"
        />
        <button disabled={busy || !value.trim()} className="btn btn-primary min-h-[34px]">
          {busy ? "Working…" : isRun ? "Analyse run" : "Watch"}
        </button>
      </div>
      {message && <p className={`text-xs font-semibold ${message.ok ? "text-teal" : "text-coral"}`}>{message.text}</p>}
    </form>
  );
}

function WatchSwitch({ on, label, onClick, busy }: { on: boolean; label: string; onClick: () => void; busy: boolean }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={busy}
      onClick={onClick}
      className={`relative h-[22px] w-10 shrink-0 rounded-full border border-rim transition-colors duration-300 disabled:opacity-50 ${on ? "bg-teal" : "bg-track"}`}
    >
      <span
        className={`absolute top-[2px] size-4 rounded-full bg-white shadow-[0_1px_3px_rgb(0_0_0/25%)] transition-all duration-300 ${on ? "left-[20px]" : "left-[2px]"}`}
      />
    </button>
  );
}

function Summary({
  icon: Icon,
  label,
  value,
  accent,
}: {
  icon: LucideIcon;
  label: string;
  value: string;
  accent?: boolean;
}) {
  return (
    <div data-enter className={`flex items-center gap-3 px-4 py-3.5 ${accent ? "card-teal" : "card"}`}>
      <span className={accent ? "grid size-[38px] place-items-center rounded-xl bg-white/15" : "icon-tile"}>
        <Icon className="size-4" aria-hidden="true" />
      </span>
      <div className="min-w-0">
        <strong className="block text-2xl leading-none font-extrabold tracking-[-0.04em]">{value}</strong>
        <span className={`text-[11px] font-bold ${accent ? "text-white/80" : "text-muted"}`}>{label}</span>
      </div>
    </div>
  );
}

function RepoTile({
  repo,
  openIncidents,
  now,
  busy,
  onToggle,
  onSettings,
}: {
  repo: GitHubRepo;
  openIncidents: number;
  now: number;
  busy: boolean;
  onToggle: () => void;
  onSettings?: () => void;
}) {
  const [owner, name] = repo.full_name.split("/");
  const color = repo.language ? (LANGUAGE_COLORS[repo.language] ?? "var(--muted)") : null;
  return (
    <li
      className={`card glass-hover flex min-h-[150px] flex-col gap-3 p-4 ${repo.enabled ? "border-[color-mix(in_srgb,var(--teal)_45%,var(--rim))]" : ""}`}
    >
      <div className="flex items-start gap-3">
        <span className="icon-tile text-muted">
          <FolderGit2 className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-[11px] font-semibold text-muted">{owner}</p>
          <a
            href={repo.html_url ?? `https://github.com/${repo.full_name}`}
            target="_blank"
            rel="noreferrer"
            title={repo.full_name}
            className="group/link flex items-center gap-1 text-[15px] leading-tight font-extrabold tracking-tight"
          >
            <span className="truncate">{name}</span>
            <ArrowUpRight
              className="size-3.5 shrink-0 text-muted opacity-0 transition-opacity group-hover/link:opacity-100"
              aria-hidden="true"
            />
          </a>
        </div>
        {onSettings && (
          <button
            type="button"
            onClick={onSettings}
            aria-label={`Settings for ${repo.full_name}`}
            title="Repository policy"
            className="rounded-full p-1.5 text-muted transition hover:bg-inner hover:text-ink"
          >
            <SlidersHorizontal className="size-4" aria-hidden="true" />
          </button>
        )}
        <WatchSwitch on={repo.enabled} busy={busy} label={`Watch ${repo.full_name}`} onClick={onToggle} />
      </div>

      <p className="line-clamp-2 min-h-[2lh] text-xs leading-relaxed text-muted">
        {repo.description || <span className="opacity-60">No description</span>}
      </p>

      {repo.workflows && (
        <div className="flex flex-wrap gap-1.5">
          {repo.workflows.length === 0 ? (
            <span className="chip border border-dashed border-line text-muted">No CI workflow</span>
          ) : (
            repo.workflows.slice(0, 3).map((w) => (
              <span key={w} title={w} className="chip border border-line bg-inner font-mono text-[10.5px] font-medium">
                <GitBranch className="size-3" aria-hidden="true" />
                {w.split("/").pop()}
              </span>
            ))
          )}
          {repo.workflows.length > 3 && <span className="chip text-muted">+{repo.workflows.length - 3}</span>}
        </div>
      )}

      <div className="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[11px] font-semibold text-muted">
        {color && (
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-full" style={{ background: color }} aria-hidden="true" />
            {repo.language}
          </span>
        )}
        {repo.pushed_at && now > 0 && <span>Updated {timeAgo(repo.pushed_at, now)}</span>}
        <span className="ml-auto flex items-center gap-1.5">
          {repo.private && (
            <span className="chip border border-line bg-inner">
              <Lock className="size-3" aria-hidden="true" /> Private
            </span>
          )}
          {repo.archived && <span className="chip border border-line bg-inner">Archived</span>}
          {openIncidents > 0 && <span className="chip bg-coral/14 text-coral">{openIncidents} open</span>}
          {repo.enabled && (
            <span className="chip bg-teal/15 text-teal">
              <span className="size-1.5 animate-pulse rounded-full bg-teal" aria-hidden="true" /> Watching
            </span>
          )}
        </span>
      </div>
    </li>
  );
}

export function RepositoryManager() {
  const [github, setGithub] = useState<GitHubRepo[] | null>(null);
  const [connected, setConnected] = useState<Repository[]>([]);
  const [githubError, setGithubError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [now, setNow] = useState(0);
  const [limit, setLimit] = useState(PAGE);
  const [showNoCi, setShowNoCi] = useState(false);
  const [editing, setEditing] = useState<GitHubRepo | null>(null);

  const load = useCallback(() => {
    api
      .githubRepos()
      .then((r) => {
        setGithub(r);
        setGithubError(null);
        setNow(Date.now());
      })
      .catch((e: Error) => {
        setGithub([]);
        setGithubError(e.message);
      });
    api
      .repos()
      .then(setConnected)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  // Connected repos the token can't list (e.g. added by URL from another account) still show up.
  const rows = useMemo(() => {
    const listed = github ?? [];
    const names = new Set(listed.map((r) => r.full_name.toLowerCase()));
    const extra: GitHubRepo[] = connected
      .filter((c) => !names.has(c.full_name.toLowerCase()))
      .map((c) => ({
        full_name: c.full_name,
        description: null,
        private: false,
        archived: false,
        default_branch: c.default_branch,
        language: null,
        pushed_at: null,
        html_url: `https://github.com/${c.full_name}`,
        connected_id: c.id,
        enabled: c.enabled,
        workflows: null,
      }));
    return [...extra, ...listed];
  }, [github, connected]);

  const openCounts = useMemo(() => new Map(connected.map((c) => [c.id, c.open_incidents])), [connected]);
  const totalOpen = connected.reduce((n, c) => n + c.open_incidents, 0);
  const q = query.toLowerCase().trim();
  // Only repositories with a pipeline are worth watching; watched ones always stay visible.
  const withoutCi = rows.filter((r) => !r.enabled && !hasCi(r)).length;
  const pipelineCount = rows.filter(hasCi).length;
  const matches = rows.filter(
    (r) =>
      (showNoCi || r.enabled || hasCi(r)) &&
      (!q || `${r.full_name} ${r.description ?? ""} ${r.language ?? ""}`.toLowerCase().includes(q)) &&
      (filter === "all" || (filter === "watched" ? r.enabled : !r.enabled)),
  );
  const watched = matches.filter((r) => r.enabled);
  const others = matches.filter((r) => !r.enabled);
  const watchingCount = rows.filter((r) => r.enabled).length;

  const toggle = async (r: GitHubRepo) => {
    setBusy(r.full_name);
    setError(null);
    try {
      if (r.connected_id) await api.updateRepo(r.connected_id, { enabled: !r.enabled });
      else await api.connectRepo(r.full_name);
      load();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const tiles = (list: GitHubRepo[]) => (
    <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
      {list.map((r) => (
        <RepoTile
          key={r.full_name}
          repo={r}
          now={now}
          busy={busy === r.full_name}
          openIncidents={r.connected_id ? (openCounts.get(r.connected_id) ?? 0) : 0}
          onToggle={() => toggle(r)}
          onSettings={r.connected_id && r.enabled ? () => setEditing(r) : undefined}
        />
      ))}
    </ul>
  );

  return (
    <div className="flex flex-col gap-6">
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)]">
        <div className="grid grid-cols-3 gap-3 lg:grid-cols-1 lg:grid-rows-3">
          <Summary icon={Eye} label="Watching" value={github === null ? "–" : String(watchingCount)} accent />
          <Summary icon={GitBranch} label="With CI pipelines" value={github === null ? "–" : String(pipelineCount)} />
          <Summary icon={Siren} label="Open incidents" value={String(totalOpen)} />
        </div>
        <PasteLink onDone={load} />
      </div>

      <div
        data-enter
        className="glass-rail sticky top-3 z-[5] flex flex-wrap items-center gap-3 rounded-full py-1.5 pr-1.5 pl-4"
      >
        <Search className="size-4 text-muted" aria-hidden="true" />
        <input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setLimit(PAGE);
          }}
          placeholder="Search your repositories"
          aria-label="Search repositories"
          className="min-w-0 flex-1 bg-transparent text-sm outline-none"
        />
        <div role="group" aria-label="Show" className="flex rounded-full border border-rim bg-inner p-[3px]">
          {(["all", "watched", "unwatched"] as Filter[]).map((f) => (
            <button
              key={f}
              type="button"
              aria-pressed={filter === f}
              onClick={() => {
                setFilter(f);
                setLimit(PAGE);
              }}
              className={`rounded-full px-3.5 py-1.5 text-[11px] font-extrabold capitalize transition-colors ${filter === f ? "bg-primary text-primary-ink shadow-sm" : "text-muted hover:text-ink"}`}
            >
              {f}
            </button>
          ))}
        </div>
      </div>

      {githubError && (
        <p className="card border-coral/40 p-4 text-sm text-coral">
          {githubError}. Check GITHUB_TOKEN in .env; you can still paste a link above.
        </p>
      )}
      {error && <p className="text-sm font-semibold text-coral">{error}</p>}

      {github === null && (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-hidden="true">
          {Array.from({ length: 6 }, (_, i) => (
            <li key={i} className="card h-[150px] animate-pulse opacity-60" />
          ))}
        </ul>
      )}

      {watched.length > 0 && (
        <section data-enter className="flex flex-col gap-3">
          <h2 className="eyebrow flex items-center gap-2">
            <Activity className="size-3.5" aria-hidden="true" /> Watching · {watched.length}
          </h2>
          {tiles(watched)}
        </section>
      )}

      {others.length > 0 && (
        <section data-enter className="flex flex-col gap-3">
          <h2 className="eyebrow flex items-center gap-2">
            <FolderGit2 className="size-3.5" aria-hidden="true" /> Ready to watch · {others.length}
          </h2>
          {tiles(others.slice(0, limit))}
          {others.length > limit && (
            <button type="button" onClick={() => setLimit(limit + PAGE)} className="btn mx-auto mt-1 px-6">
              Show {Math.min(PAGE, others.length - limit)} more
            </button>
          )}
        </section>
      )}

      {github !== null && matches.length === 0 && (
        <div className="card p-10 text-center text-sm text-muted">
          {q
            ? `No repositories match “${query}”.`
            : "None of your repositories has a GitHub Actions workflow yet. Add one under .github/workflows/."}
        </div>
      )}

      {github !== null && withoutCi > 0 && (
        <p className="text-center text-xs text-muted">
          {showNoCi
            ? `Showing ${withoutCi} repositories without a CI workflow.`
            : `${withoutCi} repositories without a GitHub Actions workflow are hidden.`}{" "}
          <button type="button" onClick={() => setShowNoCi(!showNoCi)} className="link">
            {showNoCi ? "Hide them" : "Show them"}
          </button>
        </p>
      )}

      <p className="text-center text-[11px] text-muted">
        Watched repositories are checked every few minutes. Add a webhook for instant detection (see the README).
      </p>
      {editing?.connected_id && (
        <RepoSettingsDialog repoId={editing.connected_id} name={editing.full_name} close={() => setEditing(null)} />
      )}
    </div>
  );
}
