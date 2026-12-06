"use client";

import { useGSAP } from "@gsap/react";
import { gsap } from "gsap";
import { GitPullRequest, Moon, Radar, ShieldCheck, Sparkles, Sun } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { GitHubMark, Logo } from "@/components/ui/app-shell";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { setTheme, useTheme } from "@/lib/theme";

const STEPS = [
  { icon: Radar, title: "Detects", text: "Watches your GitHub Actions and spots failed runs within seconds." },
  {
    icon: Sparkles,
    title: "Diagnoses",
    text: "An AI agent reads the logs and code, finds the cause and writes a fix.",
  },
  {
    icon: GitPullRequest,
    title: "You approve",
    text: "Review the patch; one click opens a pull request. Nothing merges by itself.",
  },
];

export function LoginCard() {
  const { me, loading } = useSession();
  const router = useRouter();
  const error = useSearchParams().get("error");
  const theme = useTheme();
  const ref = useRef<HTMLDivElement>(null);

  const signedIn = !!me && (!me.auth_enabled || !!me.user);
  useEffect(() => {
    if (me?.auth_enabled && me.user) router.replace("/");
  }, [me, router]);

  useGSAP(
    () => {
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
      gsap.from("[data-enter]", {
        y: 18,
        opacity: 0,
        stagger: 0.07,
        duration: 0.6,
        ease: "power3.out",
        clearProps: "all",
      });
    },
    { scope: ref },
  );

  return (
    <div ref={ref} className="glass-stage relative w-full max-w-[880px] overflow-hidden rounded-[34px]">
      <button
        type="button"
        aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} theme`}
        onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setTheme(theme === "dark" ? "light" : "dark", { x: r.left + r.width / 2, y: r.top + r.height / 2 });
        }}
        className="absolute top-4 right-4 z-10 grid size-10 place-items-center rounded-full border border-line bg-inner hover:bg-raised"
      >
        {theme === "dark" ? (
          <Sun className="size-4" aria-hidden="true" />
        ) : (
          <Moon className="size-4" aria-hidden="true" />
        )}
      </button>

      <div className="grid md:grid-cols-[1.1fr_1fr]">
        <section className="flex flex-col gap-6 p-7 md:p-10">
          <div data-enter className="flex items-center gap-3">
            <span className="grid size-11 place-items-center rounded-full bg-pick text-pick-ink shadow-sm">
              <Logo />
            </span>
            <div>
              <strong className="block text-xs font-extrabold tracking-[.17em] uppercase">Pipeline Stabilizer</strong>
              <small className="text-[11px] text-muted">CI/CD autopilot · you approve</small>
            </div>
          </div>
          <div data-enter>
            <h1 className="text-[clamp(30px,4vw,46px)] leading-[1.03] font-extrabold tracking-[-0.055em]">
              Keep your pipelines green.
            </h1>
            <p className="mt-3 max-w-md text-sm text-muted">
              Sign in with GitHub to see your repositories, failed runs and the fixes waiting for your review.
            </p>
          </div>
          <ul className="flex flex-col gap-2.5">
            {STEPS.map(({ icon: Icon, title, text }) => (
              <li key={title} data-enter className="card flex items-start gap-3 p-3">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-inner text-teal">
                  <Icon className="size-4" aria-hidden="true" />
                </span>
                <span>
                  <strong className="block text-sm">{title}</strong>
                  <small className="text-xs text-muted">{text}</small>
                </span>
              </li>
            ))}
          </ul>
        </section>

        <section className="flex flex-col justify-center gap-4 border-t border-line bg-inner/40 p-7 md:border-t-0 md:border-l md:p-10">
          <div data-enter>
            <h2 className="text-xl font-extrabold tracking-tight">Sign in</h2>
            <p className="mt-1 text-xs text-muted">Only GitHub accounts allowed on this server can sign in.</p>
          </div>

          {error && (
            <p data-enter role="alert" className="rounded-xl border border-coral/40 bg-coral/10 p-3 text-sm text-coral">
              {error}
            </p>
          )}

          {loading ? (
            <p className="text-sm text-muted">Checking your session…</p>
          ) : !me ? (
            <p className="text-sm text-coral">Can&apos;t reach the API. Is the backend running?</p>
          ) : me.auth_enabled ? (
            <a data-enter href={api.loginUrl} className="btn btn-primary min-h-12 text-sm">
              <GitHubMark /> Continue with GitHub
            </a>
          ) : (
            <div data-enter className="flex flex-col gap-3">
              <p className="rounded-xl border border-line bg-inner p-3 text-sm text-muted">
                Sign-in is off on this server (local mode). Anyone who can open this page can use it.
              </p>
              <Link href="/" className="btn btn-primary min-h-12 text-sm">
                Continue to the dashboard
              </Link>
            </div>
          )}
          {signedIn && me?.user && <p className="text-xs text-muted">Signed in as @{me.user}. Redirecting…</p>}

          <p data-enter className="flex items-start gap-2 text-[11px] text-muted">
            <ShieldCheck className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
            We only read your public GitHub profile to know who you are. Repository access comes from the server&apos;s
            own token, and the tool only writes to its own <code className="font-mono">stabilizer/…</code> branches.
          </p>
        </section>
      </div>
    </div>
  );
}
