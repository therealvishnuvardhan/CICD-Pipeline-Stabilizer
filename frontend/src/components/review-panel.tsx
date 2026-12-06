"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { DiffView } from "@/components/diff-view";
import { api, ApiError, type IncidentDetail, type Patch, type ReviewDecision } from "@/lib/api";

const PatchEditor = dynamic(() => import("@/components/patch-editor"), {
  ssr: false,
  loading: () => <p className="py-8 text-center text-xs text-slate-500">Loading editor…</p>,
});

const VALIDATION: Record<string, [string, string]> = {
  applies: ["✓ applies cleanly to the failing commit", "text-emerald-600"],
  verified: ["✓ verified in sandbox", "text-emerald-600"],
  failed: ["✗ does not apply", "text-rose-600"],
};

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
      <section className="flex flex-col gap-3 rounded-xl border border-slate-200 p-5 dark:border-slate-800">
        <h2 className="text-sm font-semibold">No patch yet</h2>
        <p className="text-sm text-slate-500">The agent could not write a patch that applies. Give it a hint and try again.</p>
        <FeedbackBox
          value={text}
          onChange={setText}
          placeholder="e.g. The fix belongs in calculator/core.py, not in the test."
          busy={busy}
          submitLabel="Try again with this hint"
          onSubmit={() => submit({ decision: "regenerate", feedback: text })}
        />
        {error && <p className="text-sm text-rose-600">{error}</p>}
      </section>
    );
  }

  const [validationLabel, validationStyle] = VALIDATION[patch.validation_status] ?? [patch.validation_status, "text-slate-500"];

  return (
    <section className="flex flex-col gap-3 rounded-xl border border-slate-200 p-5 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-sm font-semibold">Proposed patch</h2>
        {incident.patches.length > 1 ? (
          <select
            aria-label="Patch version"
            value={versionIndex}
            onChange={(e) => {
              setVersionIndex(Number(e.target.value));
              setMode("view");
              setEdits({});
            }}
            className="rounded-md border border-slate-300 bg-transparent px-2 py-1 text-xs dark:border-slate-700"
          >
            {incident.patches.map((p, i) => (
              <option key={p.id} value={i}>
                v{p.version} · {PATCH_STATUS[p.status]}
              </option>
            ))}
          </select>
        ) : (
          <span className="text-xs text-slate-500">
            v{patch.version} · {PATCH_STATUS[patch.status]}
          </span>
        )}
        {patch.risk_level && (
          <span className={`text-xs ${risky ? "font-medium text-rose-600" : "text-slate-500"}`}>risk: {patch.risk_level}</span>
        )}
        <span className={`text-xs ${validationStyle}`}>{validationLabel}</span>
        <span className="ml-auto text-xs text-slate-500">
          {patch.files_changed.length} file(s) · {patch.model}
        </span>
      </div>

      {typeof patch.rationale.explanation === "string" && <p className="text-sm">{patch.rationale.explanation}</p>}
      {typeof patch.rationale.feedback === "string" && patch.rationale.feedback && (
        <p className="text-xs text-slate-500">Written after reviewer feedback: “{patch.rationale.feedback}”</p>
      )}
      {Array.isArray(patch.rationale.notes) && patch.rationale.notes.length > 0 && (
        <p className="text-xs text-amber-600">{(patch.rationale.notes as string[]).join(" ")}</p>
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

      {typeof patch.rationale.test_plan === "string" && (
        <p className="text-xs text-slate-500">
          <span className="font-medium">Test plan:</span> {patch.rationale.test_plan}
        </p>
      )}

      {incident.analysis?.pr_error && reviewable && (
        <p className="rounded-md bg-rose-50 p-3 text-sm text-rose-700 dark:bg-rose-950 dark:text-rose-300">
          Could not open the pull request: {incident.analysis.pr_error}
        </p>
      )}

      {reviewable && mode !== "feedback" && mode !== "reject" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
          <button
            onClick={approve}
            disabled={busy}
            className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
          >
            {edited.length ? `Approve with my edits (${edited.length} file${edited.length > 1 ? "s" : ""})` : "Approve & open PR"}
          </button>
          {patch.files.length > 0 && (
            <button
              onClick={() => setMode(mode === "edit" ? "view" : "edit")}
              disabled={busy}
              className="rounded-md border border-slate-300 px-3 py-1.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-900"
            >
              {mode === "edit" ? "Show diff" : "Edit before approving"}
            </button>
          )}
          {edited.length > 0 && (
            <button onClick={() => setEdits({})} disabled={busy} className="text-xs text-slate-500 hover:underline">
              Discard edits
            </button>
          )}
          <span className="ml-auto" />
          {canRegenerate && (
            <button
              onClick={() => setMode("feedback")}
              disabled={busy}
              className="rounded-md border border-slate-300 px-3 py-1.5 text-xs hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-900"
            >
              Request changes
            </button>
          )}
          <button
            onClick={() => setMode("reject")}
            disabled={busy}
            className="rounded-md border border-rose-300 px-3 py-1.5 text-xs text-rose-700 hover:bg-rose-50 dark:border-rose-900 dark:text-rose-400 dark:hover:bg-rose-950"
          >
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
      {error && <p className="text-sm text-rose-600">{error}</p>}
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
    <div className="flex flex-col gap-2 border-t border-slate-200 pt-3 dark:border-slate-800">
      <textarea
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        placeholder={props.placeholder}
        rows={3}
        maxLength={4000}
        className="rounded-md border border-slate-300 bg-transparent p-2 text-sm dark:border-slate-700"
      />
      <div className="flex gap-2">
        <button
          onClick={props.onSubmit}
          disabled={props.busy || (required && !props.value.trim())}
          className={`rounded-md px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 ${
            props.danger ? "bg-rose-600 hover:bg-rose-700" : "bg-slate-900 dark:bg-slate-100 dark:text-slate-900"
          }`}
        >
          {props.busy ? "Sending…" : props.submitLabel}
        </button>
        {props.onCancel && (
          <button onClick={props.onCancel} disabled={props.busy} className="text-xs text-slate-500 hover:underline">
            Cancel
          </button>
        )}
      </div>
    </div>
  );
}
