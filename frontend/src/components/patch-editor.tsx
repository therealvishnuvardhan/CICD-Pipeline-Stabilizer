"use client";

// Monaco reads `window` when imported, so this module is only ever loaded with next/dynamic({ ssr: false }).
import { DiffEditor } from "@monaco-editor/react";
import { useState, useSyncExternalStore } from "react";
import type { PatchFile } from "@/lib/api";

const LANGUAGES: Record<string, string> = {
  py: "python",
  ts: "typescript",
  tsx: "typescript",
  js: "javascript",
  jsx: "javascript",
  mjs: "javascript",
  json: "json",
  yml: "yaml",
  yaml: "yaml",
  toml: "ini",
  md: "markdown",
  sh: "shell",
  go: "go",
  rs: "rust",
  java: "java",
  Dockerfile: "dockerfile",
};

function language(path: string): string {
  const name = path.split("/").pop() ?? path;
  return LANGUAGES[name] ?? LANGUAGES[name.split(".").pop() ?? ""] ?? "plaintext";
}

const DARK = "(prefers-color-scheme: dark)";

function subscribe(onChange: () => void): () => void {
  const query = window.matchMedia(DARK);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

function useDarkMode(): boolean {
  return useSyncExternalStore(subscribe, () => window.matchMedia(DARK).matches, () => false);
}

/** Side-by-side diff per file: the left side is the failing commit (read-only), the right side is editable. */
export default function PatchEditor({
  files,
  values,
  onChange,
}: {
  files: PatchFile[];
  values: Record<string, string>;
  onChange: (path: string, content: string) => void;
}) {
  const [active, setActive] = useState(files[0]?.path ?? "");
  const dark = useDarkMode();
  const file = files.find((f) => f.path === active) ?? files[0];
  if (!file) return null;

  return (
    <div className="flex flex-col gap-2">
      {files.length > 1 && (
        <div className="flex flex-wrap gap-1">
          {files.map((f) => (
            <button
              key={f.path}
              onClick={() => setActive(f.path)}
              className={`rounded px-2 py-1 font-mono text-xs ${
                f.path === file.path
                  ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              {f.path}
              {values[f.path] !== f.updated && " •"}
            </button>
          ))}
        </div>
      )}
      <div className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-800">
        <DiffEditor
          key={file.path}
          height="420px"
          language={language(file.path)}
          original={file.original ?? ""}
          modified={values[file.path] ?? file.updated}
          theme={dark ? "vs-dark" : "light"}
          onMount={(editor) => {
            const model = editor.getModifiedEditor();
            model.onDidChangeModelContent(() => onChange(file.path, model.getValue()));
          }}
          options={{
            renderSideBySide: true,
            originalEditable: false,
            readOnly: false,
            minimap: { enabled: false },
            fontSize: 12,
            scrollBeyondLastLine: false,
            renderOverviewRuler: false,
          }}
        />
      </div>
    </div>
  );
}
