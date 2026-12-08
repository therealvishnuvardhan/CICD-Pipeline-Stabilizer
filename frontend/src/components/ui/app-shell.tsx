"use client";

import { useGSAP } from "@gsap/react";
import { gsap } from "gsap";
import {
  BarChart3,
  Bell,
  ChevronRight,
  FolderGit2,
  LayoutDashboard,
  LogOut,
  Moon,
  Search,
  Settings,
  Siren,
  Sun,
  X,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { StatusBadge } from "@/components/badges";
import { api, type IncidentSummary } from "@/lib/api";
import { canView, useSession } from "@/lib/session";
import { setTheme, useTheme } from "@/lib/theme";
import { useLiveEvents } from "@/lib/use-live-events";

gsap.registerPlugin(useGSAP);

type View = { href: string; label: string; short: string; icon: LucideIcon; prompt: string; description: string };

const VIEWS: View[] = [
  {
    href: "/",
    label: "Dashboard",
    short: "Home",
    icon: LayoutDashboard,
    prompt: "What needs my attention?",
    description: "Pipeline health across connected repositories",
  },
  {
    href: "/incidents",
    label: "Incidents",
    short: "Incidents",
    icon: Siren,
    prompt: "Find an incident…",
    description: "Failures, diagnoses and patches awaiting review",
  },
  {
    href: "/repositories",
    label: "Repositories",
    short: "Repos",
    icon: FolderGit2,
    prompt: "Find a repository…",
    description: "Your GitHub repositories and which ones are watched",
  },
  {
    href: "/metrics",
    label: "Metrics",
    short: "Metrics",
    icon: BarChart3,
    prompt: "Jump to…",
    description: "Failure rate, recovery time, patch acceptance and flaky tests",
  },
  {
    href: "/settings",
    label: "Settings",
    short: "Settings",
    icon: Settings,
    prompt: "Jump to…",
    description: "AI model, GitHub access, tracing and patch policy",
  },
];

function activeView(pathname: string): View {
  return VIEWS.find((v) => (v.href === "/" ? pathname === "/" : pathname.startsWith(v.href))) ?? VIEWS[0];
}

/** Top bar with its search and notification dialogs. Reads the pathname, so it renders inside <Suspense>. */
export function ShellTopBar() {
  const view = activeView(usePathname());
  const [modal, setModal] = useState<"search" | "notifications" | null>(null);
  const openSearch = useCallback(() => setModal("search"), []);
  useSearchShortcut(openSearch);
  return (
    <>
      <TopBar view={view} openSearch={openSearch} openNotifications={() => setModal("notifications")} />
      {modal === "search" && <QuickSearch close={() => setModal(null)} />}
      {modal === "notifications" && <Notifications close={() => setModal(null)} />}
    </>
  );
}

export function ShellDock({ side = false }: { side?: boolean }) {
  return <Dock side={side} active={activeView(usePathname())} />;
}

/** Holds the page back until the session is known; sends signed-out users to /login.
 *  The page is always rendered (Next validates every segment for instant navigation), only hidden. */
export function SessionGate({ children }: { children: ReactNode }) {
  const router = useRouter();
  const { me, loading, error } = useSession();
  const mustSignIn = !!me && me.auth_enabled && !me.user;
  useEffect(() => {
    if (mustSignIn) router.replace("/login");
  }, [mustSignIn, router]);
  const allowed = !loading && !error && canView(me);
  return (
    <>
      {loading && <p className="text-sm text-muted">Loading…</p>}
      {!loading && error && <ApiDown message={error} />}
      {!loading && !error && !canView(me) && <p className="text-sm text-muted">Redirecting to sign in…</p>}
      <div hidden={!allowed}>{children}</div>
    </>
  );
}

function ApiDown({ message }: { message: string }) {
  return (
    <div className="card max-w-xl p-6">
      <h1 className="text-lg font-bold">Can&apos;t reach the API</h1>
      <p className="mt-2 text-sm text-muted">
        {message}. Is the backend running? Start it with <code className="font-mono">docker compose up -d</code>.
      </p>
    </div>
  );
}

/** Fades and lifts the page in on navigation; children marked data-enter stagger in. */
export function PageTransition({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useGSAP(
    () => {
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
      const tl = gsap.timeline({ defaults: { ease: "power3.out" } });
      tl.fromTo(
        ref.current,
        { opacity: 0.4, filter: "blur(6px)" },
        { opacity: 1, filter: "blur(0px)", duration: 0.32, clearProps: "opacity,filter" },
      );
      const items = ref.current?.querySelectorAll("[data-enter]");
      if (items?.length)
        tl.from(items, { y: 16, opacity: 0, stagger: 0.045, duration: 0.5, clearProps: "transform,opacity" }, 0.04);
    },
    { scope: ref },
  );
  return <div ref={ref}>{children}</div>;
}

function TopBar({
  view,
  openSearch,
  openNotifications,
}: {
  view: View;
  openSearch: () => void;
  openNotifications: () => void;
}) {
  return (
    <header className="glass-rail grid min-h-[60px] grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 rounded-[21px] px-3 py-2 md:grid-cols-[minmax(0,1fr)_minmax(240px,420px)_minmax(0,1fr)] md:rounded-full md:py-1.5 md:pl-4">
      <Link href="/" className="flex min-w-0 items-center gap-2.5">
        <span className="grid size-9 place-items-center rounded-xl bg-pick text-pick-ink shadow-sm">
          <Logo />
        </span>
        <span className="min-w-0">
          <strong className="block truncate text-xs font-extrabold tracking-[.17em] uppercase">
            Pipeline Stabilizer
          </strong>
          <small className="flex items-center gap-1.5 font-mono text-[10px] text-muted">
            <span className="live-dot size-1.5 rounded-full bg-teal text-teal" aria-hidden="true" />
            agent online · v0.3
          </small>
        </span>
      </Link>
      <button
        type="button"
        onClick={openSearch}
        aria-label="Search incidents and pages"
        className="group col-span-2 flex min-h-[43px] items-center gap-2.5 rounded-full border border-line bg-inner py-1 pr-3.5 pl-2 text-left shadow-[inset_0_1px_0_var(--gloss)] transition-[border-color,box-shadow,background-color] duration-300 hover:border-[rgb(var(--glow)/28%)] hover:bg-raised md:col-span-1"
      >
        <span className="orb size-[25px] shrink-0 rounded-full" aria-hidden="true" />
        <span key={view.href} className="prompt-in truncate text-xs font-bold">
          {view.prompt}
        </span>
        <kbd className="ml-auto hidden rounded-md border border-line bg-inner px-1.5 py-0.5 font-mono text-[10px] text-muted sm:inline">
          Ctrl K
        </kbd>
        <Search
          className="size-[15px] shrink-0 text-muted transition-[color,transform] duration-300 group-hover:scale-110 group-hover:text-ink"
          aria-hidden="true"
        />
      </button>
      <div className="col-start-2 row-start-1 flex justify-end gap-1.5 md:col-start-3">
        <ThemeToggle />
        <NotificationsButton open={openNotifications} />
        <AccountButton />
      </div>
    </header>
  );
}

function IconButton({
  label,
  onClick,
  children,
  className = "",
}: {
  label: string;
  onClick: (e: MouseEvent<HTMLButtonElement>) => void;
  children: ReactNode;
  className?: string;
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      className={`relative inline-grid size-11 place-items-center rounded-full border border-line bg-inner hover:bg-raised ${className}`}
    >
      {children}
    </button>
  );
}

function ThemeToggle() {
  const theme = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <IconButton
      label={`Switch to ${next} theme`}
      onClick={(e) => {
        const r = e.currentTarget.getBoundingClientRect();
        setTheme(next, { x: r.left + r.width / 2, y: r.top + r.height / 2 });
      }}
    >
      <span className="relative size-[17px]">
        <Moon
          aria-hidden="true"
          className={`absolute inset-0 size-[17px] transition-all duration-500 ${theme === "dark" ? "scale-50 -rotate-90 opacity-0" : "scale-100 rotate-0 opacity-100"}`}
        />
        <Sun
          aria-hidden="true"
          className={`absolute inset-0 size-[17px] transition-all duration-500 ${theme === "dark" ? "scale-100 rotate-0 opacity-100" : "scale-50 rotate-90 opacity-0"}`}
        />
      </span>
    </IconButton>
  );
}

function NotificationsButton({ open }: { open: () => void }) {
  const [count, setCount] = useState(0);
  const load = useCallback(() => {
    api
      .stats()
      .then((s) => setCount(s.awaiting_review))
      .catch(() => {});
  }, []);
  useEffect(load, [load]);
  useLiveEvents((e) => {
    if (e.type === "incident.updated" || e.type === "incident.created") load();
  });
  return (
    <IconButton
      label={count ? `${count} patch(es) awaiting review` : "Notifications"}
      onClick={open}
      className="bg-raised"
    >
      <Bell className="size-[17px]" aria-hidden="true" />
      {count > 0 && (
        <span className="absolute top-1.5 right-1.5 grid min-w-4 place-items-center rounded-full bg-coral px-1 text-[9px] font-extrabold text-white ring-2 ring-surface">
          {count}
        </span>
      )}
    </IconButton>
  );
}

function AccountButton() {
  const { me } = useSession();
  const [open, setOpen] = useState(false);
  if (!me?.auth_enabled || !me.user) return null;
  return (
    <div className="relative">
      <button
        type="button"
        aria-label={`Signed in as ${me.user}`}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="grid size-11 place-items-center overflow-hidden rounded-full border border-line bg-inner"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- avatar from GitHub, sized by CSS */}
        <img src={`https://github.com/${me.user}.png?size=80`} alt="" className="size-full object-cover" />
      </button>
      {open && (
        <div className="glass-rail absolute top-[calc(100%+8px)] right-0 z-20 w-56 rounded-2xl p-2">
          <p className="px-2 py-1.5 text-xs text-muted">
            Signed in as <strong className="text-ink">@{me.user}</strong>
          </p>
          <form action={api.logoutUrl} method="post">
            <button
              type="submit"
              className="flex w-full items-center gap-2 rounded-xl px-2 py-2 text-left text-sm hover:bg-inner"
            >
              <LogOut className="size-4" aria-hidden="true" /> Sign out
            </button>
          </form>
        </div>
      )}
    </div>
  );
}

/** Navigation dock with a sliding "pill" indicator. Side variant: icons with tooltips (desktop). */
function Dock({ active, side = false }: { active: View; side?: boolean }) {
  const nav = useRef<HTMLElement>(null);
  const marker = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const container = nav.current;
    const indicator = marker.current;
    if (!container || !indicator) return;
    const adjust = () => {
      const current = container.querySelector<HTMLElement>('[aria-current="page"]');
      if (!current) return;
      indicator.style.width = `${current.offsetWidth}px`;
      indicator.style.height = `${current.offsetHeight}px`;
      indicator.style.transform = `translate(${current.offsetLeft}px, ${current.offsetTop}px)`;
      indicator.dataset.ready = "true";
    };
    const observer = new ResizeObserver(adjust);
    observer.observe(container);
    adjust();
    return () => observer.disconnect();
  }, [active]);

  return (
    <nav
      ref={nav}
      aria-label={side ? "Shortcuts" : "Main"}
      className={`glass-rail z-10 flex items-center gap-[3px] rounded-full p-1 ${
        side
          ? "absolute top-[clamp(66px,16vh,153px)] -left-6 hidden flex-col md:flex"
          : "fixed inset-x-3 bottom-[calc(9px+env(safe-area-inset-bottom))] justify-between md:absolute md:inset-x-auto md:bottom-[-24px] md:left-1/2 md:-translate-x-1/2 md:justify-start"
      }`}
    >
      <span
        ref={marker}
        aria-hidden="true"
        className="dock-indicator pointer-events-none absolute top-0 left-0 invisible rounded-full bg-pick shadow-[inset_0_1px_0_white,0_2px_7px_rgb(var(--shadow)/16%)] data-[ready=true]:visible"
      />
      {VIEWS.map((v) => {
        const current = v.href === active.href;
        const Icon = v.icon;
        return (
          <Link
            key={v.href}
            href={v.href}
            aria-label={v.label}
            aria-current={current ? "page" : undefined}
            className={`group relative z-[1] flex min-h-11 min-w-11 items-center justify-center gap-1.5 rounded-full text-[11px] font-extrabold whitespace-nowrap ${
              side ? "p-0" : "flex-1 flex-col gap-0.5 px-1 md:flex-none md:flex-row md:px-3.5"
            } ${current ? "text-pick-ink" : "hover:bg-inner"}`}
          >
            <Icon className="size-4" aria-hidden="true" />
            {!side && (
              <>
                <span className="hidden md:inline">{v.label}</span>
                <span className="text-[9.5px] md:hidden">{v.short}</span>
              </>
            )}
            {side && (
              <span className="pointer-events-none absolute left-[calc(100%+7px)] hidden rounded-lg border border-rim bg-surface px-2.5 py-1.5 text-ink shadow-md group-hover:inline group-focus-visible:inline">
                {v.label}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );
}

function Dialog({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const label = useId();
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    dialog?.querySelector("input")?.focus();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={label}
      // Let the closing transition finish before React removes the dialog.
      onClose={() => setTimeout(close, 320)}
      onClick={(e) => {
        if (e.target === e.currentTarget) e.currentTarget.close();
      }}
      className="glass-dialog m-auto mt-[12vh] w-full max-w-[min(calc(100%-26px),560px)] rounded-[24px] p-0 text-ink"
    >
      <section className="p-[18px]">
        <header className="mb-3 flex items-center justify-between gap-3 pl-1">
          <h2 id={label} className="eyebrow">
            {title}
          </h2>
          <IconButton label="Close" onClick={() => ref.current?.close()}>
            <X className="size-4" aria-hidden="true" />
          </IconButton>
        </header>
        {children}
      </section>
    </dialog>
  );
}

function ResultRow({
  href,
  icon,
  title,
  detail,
  aside,
  onPick,
}: {
  href: string;
  icon: ReactNode;
  title: string;
  detail: string;
  aside?: ReactNode;
  onPick: () => void;
}) {
  return (
    <Link
      href={href}
      onClick={onPick}
      className="group flex w-full items-center gap-3 rounded-xl border border-line bg-inner p-2.5 text-left transition-[border-color,background-color,box-shadow] duration-200 hover:border-[rgb(var(--glow)/28%)] hover:bg-raised focus-visible:border-[rgb(var(--glow)/28%)]"
    >
      <span className="text-muted">{icon}</span>
      <span className="min-w-0 flex-1">
        <strong className="block truncate text-sm">{title}</strong>
        <small className="block truncate text-xs text-muted">{detail}</small>
      </span>
      {aside}
      <ChevronRight
        className="size-4 text-muted transition-transform duration-200 group-hover:translate-x-0.5 group-hover:text-ink"
        aria-hidden="true"
      />
    </Link>
  );
}

function QuickSearch({ close }: { close: () => void }) {
  const [query, setQuery] = useState("");
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  useEffect(() => {
    api
      .incidents({ limit: "100" })
      .then((r) => setIncidents(r.items))
      .catch(() => {});
  }, []);
  const terms = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const match = (text: string) => terms.every((t) => text.toLowerCase().includes(t));
  const views = VIEWS.filter((v) => match(`${v.label} ${v.description}`));
  const found = terms.length
    ? incidents.filter((i) => match(`${i.summary} ${i.repository.full_name} ${i.category} ${i.status}`)).slice(0, 8)
    : incidents.slice(0, 5);

  return (
    <Dialog title="Search" close={close}>
      <label className="pill-field mb-3 pr-3.5">
        <Search className="size-4 text-ink" aria-hidden="true" />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Incidents, repositories, pages…"
          aria-label="Search"
          className="min-h-9"
        />
        <kbd className="rounded-md border border-line px-1.5 py-0.5 font-mono text-[10px] text-muted">Esc</kbd>
      </label>
      <div className="results flex max-h-[60vh] flex-col gap-1.5 overflow-auto">
        {views.map((v) => (
          <ResultRow
            key={v.href}
            href={v.href}
            icon={<v.icon className="size-4" aria-hidden="true" />}
            title={v.label}
            detail={v.description}
            onPick={close}
          />
        ))}
        {found.length > 0 && <p className="eyebrow mt-2 px-1">Incidents</p>}
        {found.map((i) => (
          <ResultRow
            key={i.id}
            href={`/incidents/${i.id}`}
            icon={<Siren className="size-4" aria-hidden="true" />}
            title={i.summary ?? "Incident"}
            detail={i.repository.full_name}
            aside={<StatusBadge status={i.status} />}
            onPick={close}
          />
        ))}
        {views.length === 0 && found.length === 0 && <p className="p-3 text-sm text-muted">Nothing matches.</p>}
      </div>
    </Dialog>
  );
}

function Notifications({ close }: { close: () => void }) {
  const [items, setItems] = useState<IncidentSummary[] | null>(null);
  useEffect(() => {
    api
      .incidents({ status: "awaiting_review" })
      .then((r) => setItems(r.items))
      .catch(() => setItems([]));
  }, []);
  return (
    <Dialog title="Awaiting your review" close={close}>
      <div className="results flex flex-col gap-1.5">
        {items === null && <p className="p-3 text-sm text-muted">Loading…</p>}
        {items?.length === 0 && <p className="p-3 text-sm text-muted">You&apos;re all caught up.</p>}
        {items?.map((i) => (
          <ResultRow
            key={i.id}
            href={`/incidents/${i.id}`}
            icon={<Bell className="size-4" aria-hidden="true" />}
            title={i.summary ?? "Incident"}
            detail={`${i.repository.full_name} · patch ready`}
            onPick={close}
          />
        ))}
      </div>
    </Dialog>
  );
}

/** Opens search on Ctrl/Cmd+K. */
function useSearchShortcut(open: () => void): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        open();
      }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [open]);
}

export function Logo() {
  return (
    <svg viewBox="0 0 28 28" fill="none" className="size-[22px]" aria-hidden="true">
      <path
        d="M4 17.5h4.2l2.6-6.5 3.6 11 3.1-8.2 1.6 3.7H24"
        stroke="currentColor"
        strokeWidth="2.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function GitHubMark({ className = "size-5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={className} aria-hidden="true">
      <path d="M12 .3a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1-.7.1-.7.1-.7 1.2.1 1.8 1.2 1.8 1.2 1 1.8 2.8 1.3 3.5 1 0-.8.4-1.3.7-1.6-2.7-.3-5.5-1.3-5.5-6 0-1.2.5-2.3 1.3-3.1-.2-.4-.6-1.6 0-3.2 0 0 1-.3 3.4 1.2a11.5 11.5 0 0 1 6 0c2.3-1.5 3.3-1.2 3.3-1.2.6 1.6.2 2.8 0 3.2.9.8 1.3 1.9 1.3 3.2 0 4.6-2.8 5.6-5.5 5.9.5.4.9 1.1.9 2.2v3.3c0 .3.1.7.8.6A12 12 0 0 0 12 .3" />
    </svg>
  );
}
