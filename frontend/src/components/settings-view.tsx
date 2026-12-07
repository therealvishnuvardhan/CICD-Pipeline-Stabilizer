"use client";

import { Bell, Bot, FlaskConical, Info, ShieldCheck } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { GitHubMark } from "@/components/ui/app-shell";
import { api, type SettingsView as View } from "@/lib/api";

type Tone = "ok" | "warn" | "off";

function Status({ tone, children }: { tone: Tone; children: ReactNode }) {
  const style = {
    ok: "bg-teal/15 text-teal",
    warn: "bg-ochre/15 text-ochre",
    off: "bg-inner text-muted border border-line",
  }[tone];
  return (
    <span className={`chip ${style}`}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
      {children}
    </span>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-4 rounded-xl px-3 py-2 transition-colors hover:bg-inner">
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd className="text-right text-[13px] font-bold">{children}</dd>
    </div>
  );
}

function Mono({ children }: { children: ReactNode }) {
  return (
    <code className="rounded-md border border-line bg-inner px-1.5 py-0.5 font-mono text-[11.5px]">{children}</code>
  );
}

function Panel({
  icon,
  title,
  description,
  children,
}: {
  icon: ReactNode;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <section data-enter className="card glass-hover flex flex-col gap-3 p-5">
      <header className="flex items-center gap-3 px-1">
        <span className="icon-tile">{icon}</span>
        <div>
          <h2 className="text-[15px] font-extrabold tracking-tight">{title}</h2>
          <p className="text-xs text-muted">{description}</p>
        </div>
      </header>
      <dl className="flex flex-col">{children}</dl>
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

  if (error) return <p className="card p-5 text-sm text-coral">Could not load settings: {error}</p>;
  if (!s)
    return (
      <div className="grid gap-4 lg:grid-cols-2" aria-hidden="true">
        {Array.from({ length: 4 }, (_, i) => (
          <div key={i} className="card h-64 animate-pulse opacity-60" />
        ))}
      </div>
    );

  const access = s.github.mode === "app" ? "GitHub App" : s.github.mode === "token" ? "Personal access token" : null;

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          icon={<Bot className="size-4" aria-hidden="true" />}
          title="AI model"
          description="Which model diagnoses failures and writes patches"
        >
          <Row label="Provider">
            <span className="capitalize">{s.llm.provider}</span>
          </Row>
          <Row label="API key">
            {s.llm.configured ? <Status tone="ok">Set</Status> : <Status tone="warn">Missing GEMINI_API_KEY</Status>}
          </Row>
          <Row label="Fast model">
            <Mono>{s.llm.model_fast}</Mono>
          </Row>
          <Row label="Patch model">
            <Mono>{s.llm.model_smart}</Mono>
          </Row>
          <Row label="Rate limit">{s.llm.requests_per_minute} req / min</Row>
          <Row label="New incidents">
            {s.llm.auto_analyze ? (
              <Status tone="ok">Analysed automatically</Status>
            ) : (
              <Status tone="off">On request</Status>
            )}
          </Row>
        </Panel>

        <Panel
          icon={<GitHubMark className="size-4" />}
          title="GitHub"
          description="How failures are detected and fixes are pushed"
        >
          <Row label="Access">
            {access ? <Status tone="ok">{access}</Status> : <Status tone="warn">Missing GITHUB_TOKEN</Status>}
          </Row>
          <Row label="Webhook secret">
            {s.github.webhook_secret_set ? <Status tone="ok">Set</Status> : <Status tone="warn">Missing</Status>}
          </Row>
          <Row label="Polling fallback">
            {s.github.poll_interval_seconds > 0 ? (
              `Every ${Math.round(s.github.poll_interval_seconds / 60)} min`
            ) : (
              <Status tone="off">Off</Status>
            )}
          </Row>
          <Row label="Pull request label">
            <Mono>{s.github.pr_label}</Mono>
          </Row>
        </Panel>

        <Panel
          icon={<ShieldCheck className="size-4" aria-hidden="true" />}
          title="Patch policy"
          description="Limits every proposed fix must stay within"
        >
          <Row label="Files per patch">≤ {s.patch_policy.max_files}</Row>
          <Row label="Changed lines">≤ {s.patch_policy.max_changed_lines}</Row>
          <Row label="Attempts to produce a clean patch">{s.patch_policy.max_attempts}</Row>
          <Row label="Repository reads per analysis">≤ {s.patch_policy.max_tool_calls}</Row>
        </Panel>

        {s.validation && (
          <Panel
            icon={<FlaskConical className="size-4" aria-hidden="true" />}
            title="Patch validation"
            description="Every patch is re-run before review; a failed run is fed back to the agent"
          >
            <Row label="Mode">
              {s.validation.mode === "sandbox" ? (
                <Status tone="ok">Docker sandbox</Status>
              ) : s.validation.mode === "ci" ? (
                <Status tone="ok">Real CI on a temporary branch</Status>
              ) : (
                <Status tone="off">Off (VALIDATION_MODE=off)</Status>
              )}
            </Row>
            {s.validation.mode === "sandbox" && (
              <>
                <Row label="Docker">
                  {s.validation.sandbox_available === null ? (
                    <Status tone="off">Not checked yet</Status>
                  ) : s.validation.sandbox_available ? (
                    <Status tone="ok">Reachable from the worker</Status>
                  ) : (
                    <Status tone="warn">Unreachable: patches are not validated</Status>
                  )}
                </Row>
                <Row label="Limits">
                  {s.validation.cpus} CPU · {s.validation.memory} · {Math.round(s.validation.timeout_seconds / 60)} min
                </Row>
                <Row label="Network">{s.validation.network ? "On (for dependency installs)" : "Off"}</Row>
              </>
            )}
          </Panel>
        )}

        <Panel
          icon={<Bell className="size-4" aria-hidden="true" />}
          title="Access, alerts & tracing"
          description="Who can sign in and where events go"
        >
          <Row label="GitHub sign-in">
            {s.sign_in.enabled ? (
              <Status tone={s.sign_in.allowed_users > 0 ? "ok" : "warn"}>On · {s.sign_in.allowed_users} allowed</Status>
            ) : (
              <Status tone="off">Off · local mode</Status>
            )}
          </Row>
          <Row label="Slack / Discord">
            {s.notifications.configured ? <Status tone="ok">Configured</Status> : <Status tone="off">Off</Status>}
          </Row>
          <Row label="LangSmith tracing">
            {s.tracing.langsmith ? (
              <Status tone="ok">On · {s.tracing.project}</Status>
            ) : (
              <Status tone="off">Off</Status>
            )}
          </Row>
        </Panel>
      </div>

      <p data-enter className="card flex items-center gap-3 px-5 py-3.5 text-xs text-muted">
        <Info className="size-4 shrink-0" aria-hidden="true" />
        <span>
          Settings come from <Mono>.env</Mono>. Change them there and restart with <Mono>docker compose up -d</Mono>.
          Secret values are never shown here.
        </span>
      </p>
    </div>
  );
}
