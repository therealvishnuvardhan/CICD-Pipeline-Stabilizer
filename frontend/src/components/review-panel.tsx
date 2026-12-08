"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { DiffView } from "@/components/diff-view";
import { api, ApiError, type IncidentDetail, type Patch, type ReviewDecision } from "@/lib/api";

const PatchEditor = dynamic(() => import("@/components/patch-editor"), {
  ssr: false,
  loading: () => <p className="py-8 text-center text-xs text-muted">Loading editor…</p>,
});

const VALIDATION: Record<string, [string, string]> = {
  verified: ["Verified", "border-teal/40 bg-teal/10 text-teal"],
  failed: ["Still failing", "border-coral/40 bg-coral/10 text-coral"],
  applies: ["Applies cleanly", "border-line text-muted"],
  skipped: ["Not validated", "border-line text-muted"],
  error: ["Validation error", "border-ochre/40 bg-ochre/10 text-ochre"],
};

type Validation = {
  status?: string;
  summary?: string;
  mode?: string;
  failed_step?: string | null;
  duration?: number | null;
  image?: string | null;
  notes?: string[];
};

function validationStyle(status: string): [string, string] {
  return VALIDATION[status] ?? [status, "border-line text-muted"];
}

function ValidationBlock({ patch }: { patch: Patch }) {
  const v = (patch.rationale.validation ?? {}) as Validation;
  const status = v.status ?? patch.validation_status;
  const [label, style] = validationStyle(status);
  const confidence = typeof patch.rationale.confidence === "number" ? patch.rationale.confidence : null;
  const where = v.mode === "ci" ? "real CI on a temporary branch" : v.image ? `sandbox · ${v.image}` : null;
  const step = v.failed_step ? `'${v.failed_step}'` : "the failing step";
  return (
    <div className="flex flex-col gap-2 rounded-xl border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${style}`}>{label}</span>
        {v.summary && <span className="text-xs">{v.summary}</span>}
        {confidence != null && (
          <span className="ml-auto text-xs text-muted" title="Model confidence combined with the validation result">
            confidence {Math.round(confidence * 100)}%
          </span>
        )}
      </div>
      {(where || v.notes?.length) && (
        <p className="font-mono text-[11px] text-muted">{[where, ...(v.notes ?? [])].filter(Boolean).join(" · ")}</p>
      )}
      {patch.validation_output && (
        <details>
          <summary className="cursor-pointer text-xs text-muted hover:text-ink">
            {status === "failed" ? `Output of ${step}` : "Run output"}
          </summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-black/40 p-3 font-mono text-[11px] leading-relaxed text-ink/80">
            {patch.validation_output}
          </pre>
        </details>
      )}
    </div>
  );
}

const PATCH_STATUS: Record<Patch["status"], string> = {
  proposed: "awaiting review",
  approved: "approved",
  rejected: "rejected",
  superseded: "superseded by a newer version",
};

type Mode = "view" | "edit" | "feedback" | "reject";

export function ReviewPanel({ incident, onChanged }: { incident: IncidentDetail; onChanged: () => void }) {
  const [versionIndex, setVersionIndex] = useState(0);
  const [mode, setMode] = useState<Mode>("view");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const patch = incident.patches[versionIndex] ?? incident.patches[0];
  const latest = incident.patches[0];
  const reviewable = incident.status === "awaiting_review" && patch?.id === latest?.id && patch.status === "proposed";
  // Only an agent paused at review can be asked for a new patch; recommendation-only runs end instead.
  const canRegenerate = incident.status === "awaiting_review" && incident.analysis?.awaiting_review === true;
  const edited = patch ? patch.files.filter((f) => edits[f.path] !== undefined && edits[f.path] !== f.updated) : [];
  const risky = patch?.risk_level === "high";
  const policy = typeof patch?.rationale.policy === "string" ? patch.rationale.policy : null;

  const submit = async (body: ReviewDecision) => {
    setBusy(true);
    setError(null);
    try {
      await api.review(incident.id, body);
      setMode("view");
      setEdits({});
      setText("");
      onChanged();
    } catch (e) {
      const err = e as Error;
      setError(err instanceof ApiError && err.status === 401 ? "Sign in with GitHub to review patches." : err.message);
    } finally {
      setBusy(false);
    }
  };

  const approve = () => {
    if (risky && !window.confirm("This patch changes CI, Docker or deployment files. Open the pull request anyway?"))
      return;
    void submit({
      decision: "approve",
      patch_id: patch.id,
      files: edited.length ? Object.fromEntries(edited.map((f) => [f.path, edits[f.path]])) : undefined,
    });
  };

  if (!patch) {
    // The agent finished without a patch (recommendation only, or it could not write one that applies).
    if (!canRegenerate || !incident.analysis?.root_cause) return null;
    return (
      <section data-enter className="flex flex-col gap-3 card p-5">
        <h2 className="text-sm font-extrabold tracking-tight">No patch yet</h2>
        <p className="text-sm text-muted">
          The agent could not write a patch that applies. Give it a hint and try again.
        </p>
        <FeedbackBox
          value={text}
          onChange={setText}
          placeholder="e.g. The fix belongs in calculator/core.py, not in the test."
          busy={busy}
          submitLabel="Try again with this hint"
          onSubmit={() => submit({ decision: "regenerate", feedback: text })}
        />
        {error && <p className="text-sm text-coral">{error}</p>}
      </section>
    );
  }

  return (
    <section data-enter className="flex flex-col gap-3 card p-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-sm font-extrabold tracking-tight">Proposed patch</h2>
        {incident.patches.length > 1 ? (
          <select
            aria-label="Patch version"
            value={versionIndex}
            onChange={(e) => {
              setVersionIndex(Number(e.target.value));
              setMode("view");
              setEdits({});
            }}
            className="field min-h-0 rounded-full py-1 text-xs"
          >
            {incident.patches.map((p, i) => (
              <option key={p.id} value={i}>
                v{p.version} · {PATCH_STATUS[p.status]}
              </option>
            ))}
          </select>
        ) : (
          <span className="text-xs text-muted">
            v{patch.version} · {PATCH_STATUS[patch.status]}
          </span>
        )}
        {patch.risk_level && (
          <span className={`text-xs ${risky ? "font-medium text-coral" : "text-muted"}`}>risk: {patch.risk_level}</span>
        )}
        <span className={`rounded-full border px-2 py-0.5 text-[11px] ${validationStyle(patch.validation_status)[1]}`}>
          {validationStyle(patch.validation_status)[0]}
        </span>
        <span className="ml-auto text-xs text-muted">
          {patch.files_changed.length} file(s) · {patch.model}
        </span>
      </div>

      {typeof patch.rationale.explanation === "string" && <p className="text-sm">{patch.rationale.explanation}</p>}
      {typeof patch.rationale.feedback === "string" && patch.rationale.feedback && (
        <p className="text-xs text-muted">Written after reviewer feedback: “{patch.rationale.feedback}”</p>
      )}
      {Array.isArray(patch.rationale.notes) && patch.rationale.notes.length > 0 && (
        <p className="text-xs text-ochre">{(patch.rationale.notes as string[]).join(" ")}</p>
      )}

      {mode === "edit" && patch.files.length > 0 ? (
        <PatchEditor
          files={patch.files}
          values={Object.fromEntries(patch.files.map((f) => [f.path, edits[f.path] ?? f.updated]))}
          onChange={(path, content) => setEdits((prev) => ({ ...prev, [path]: content }))}
        />
      ) : (
        <DiffView diff={patch.diff} />
      )}

      <ValidationBlock patch={patch} />

      {policy && (
        <p className="rounded-xl border border-ochre/40 bg-ochre/10 p-3 text-sm text-ochre">{policy}</p>
      )}

      {typeof patch.rationale.test_plan === "string" && (
        <p className="text-xs text-muted">
          <span className="font-medium">Test plan:</span> {patch.rationale.test_plan}
        </p>
      )}

      {incident.analysis?.pr_error && reviewable && (
        <p className="rounded-xl border border-coral/40 bg-coral/10 p-3 text-sm text-coral">
          Could not open the pull request: {incident.analysis.pr_error}
        </p>
      )}

      {reviewable && mode !== "feedback" && mode !== "reject" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
          <button
            onClick={approve}
            disabled={busy || !!policy}
            title={policy ?? undefined}
            className="btn btn-success"
          >
            {edited.length
              ? `Approve with my edits (${edited.length} file${edited.length > 1 ? "s" : ""})`
              : "Approve & open PR"}
          </button>
          {patch.files.length > 0 && (
            <button onClick={() => setMode(mode === "edit" ? "view" : "edit")} disabled={busy} className="btn btn-sm">
              {mode === "edit" ? "Show diff" : "Edit before approving"}
            </button>
          )}
          {edited.length > 0 && (
            <button onClick={() => setEdits({})} disabled={busy} className="text-xs text-muted hover:underline">
              Discard edits
            </button>
          )}
          <span className="ml-auto" />
          {canRegenerate && (
            <button onClick={() => setMode("feedback")} disabled={busy} className="btn btn-sm">
              Request changes
            </button>
          )}
          <button onClick={() => setMode("reject")} disabled={busy} className="btn btn-danger btn-sm">
            Reject
          </button>
        </div>
      )}

      {reviewable && mode === "feedback" && (
        <FeedbackBox
          value={text}
          onChange={setText}
          placeholder="What should change? e.g. Fix the function instead of the test."
          busy={busy}
          submitLabel="Regenerate patch"
          onSubmit={() => submit({ decision: "regenerate", patch_id: patch.id, feedback: text })}
          onCancel={() => setMode("view")}
        />
      )}
      {reviewable && mode === "reject" && (
        <FeedbackBox
          value={text}
          onChange={setText}
          placeholder="Why? (optional, kept in the audit log)"
          busy={busy}
          submitLabel="Reject and close incident"
          danger
          onSubmit={() => submit({ decision: "reject", patch_id: patch.id, feedback: text || undefined })}
          onCancel={() => setMode("view")}
        />
      )}
      {error && <p className="text-sm text-coral">{error}</p>}
    </section>
  );
}

function FeedbackBox(props: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  busy: boolean;
  submitLabel: string;
  danger?: boolean;
  onSubmit: () => void;
  onCancel?: () => void;
}) {
  const required = !props.danger;
  return (
    <div className="flex flex-col gap-2 border-t border-line pt-3">
      <textarea
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        placeholder={props.placeholder}
        rows={3}
        maxLength={4000}
        className="field"
      />
      <div className="flex gap-2">
        <button
          onClick={props.onSubmit}
          disabled={props.busy || (required && !props.value.trim())}
          className={`btn btn-sm ${props.danger ? "btn-danger-solid" : "btn-primary"}`}
        >
          {props.busy ? "Sending…" : props.submitLabel}
        </button>
        {props.onCancel && (
          <button onClick={props.onCancel} disabled={props.busy} className="text-xs text-muted hover:underline">
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}
