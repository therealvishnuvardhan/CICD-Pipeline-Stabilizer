"""Read-only repository tools for the investigation loop. All of them read at the failing commit."""

import fnmatch
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from langchain_core.tools import BaseTool, StructuredTool

from app.providers.base import Provider, RepoRef
from app.storage import read_log

MAX_FILE_CHARS = 20_000
MAX_GREP_FILES = 40
MAX_GREP_HITS = 40
TEXT_EXTENSIONS = (
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".toml", ".cfg", ".ini", ".yml", ".yaml",
    ".txt", ".md", ".go", ".rs", ".java", ".kt", ".gradle", ".xml", ".rb", ".php", ".cs", ".sh", ".lock",
)  # fmt: skip


def _truncate(text: str, limit: int = MAX_FILE_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n... [truncated, {len(text) - limit} more characters]"


def _numbered(text: str, start: int = 1) -> str:
    return "\n".join(f"{i:>5}: {line}" for i, line in enumerate(text.splitlines(), start))


@dataclass
class RepoTools:
    provider: Provider
    repo: RepoRef
    ref: str
    log_path: str | None = None
    base_ref: str | None = None  # last green commit, for diff_since_last_green
    similar: Callable[[str], str] | None = None  # Phase 5: search of past incidents
    files_read: dict[str, str] = field(default_factory=dict)
    calls: list[str] = field(default_factory=list)
    _tree: list[str] | None = None

    def tree(self) -> list[str]:
        if self._tree is None:
            try:
                self._tree = self.provider.get_tree(self.repo, self.ref)
            except Exception:
                self._tree = []
        return self._tree

    def read(self, path: str) -> str | None:
        path = path.strip().lstrip("/")
        if path in self.files_read:
            return self.files_read[path]
        try:
            content = self.provider.read_file(self.repo, path, self.ref)
        except Exception:
            return None
        self.files_read[path] = content
        return content

    # --- tools exposed to the model --------------------------------------------------------------

    def read_file(self, path: str, start_line: int = 1, end_line: int = 400) -> str:
        """Read a file from the repository at the failing commit, with line numbers."""
        self.calls.append(f"read_file {path}")
        content = self.read(path)
        if content is None:
            return f"{path}: file not found."
        lines = content.splitlines()
        start = max(1, start_line)
        chunk = "\n".join(lines[start - 1 : max(start, end_line)])
        suffix = f"\n... ({len(lines)} lines in total)" if end_line < len(lines) else ""
        return _truncate(_numbered(chunk, start)) + suffix

    def list_files(self, pattern: str = "*") -> str:
        """List repository file paths matching a glob pattern, e.g. 'tests/*.py' or '*requirements*'."""
        self.calls.append(f"list_files {pattern}")
        paths = [
            p for p in self.tree() if fnmatch.fnmatch(p, pattern) or fnmatch.fnmatch(p.rsplit("/", 1)[-1], pattern)
        ]
        return "\n".join(paths[:200]) or "No matching files."

    def grep(self, pattern: str, path_glob: str = "*") -> str:
        """Search file contents with a regular expression. Optionally limit files with a glob like '*.py'."""
        self.calls.append(f"grep {pattern} in {path_glob}")
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            return f"Invalid regular expression: {exc}"
        candidates = [
            p
            for p in self.tree()
            if p.endswith(TEXT_EXTENSIONS)
            and (fnmatch.fnmatch(p, path_glob) or fnmatch.fnmatch(p.rsplit("/", 1)[-1], path_glob))
            and not p.startswith(("node_modules/", ".git/", "dist/", "build/"))
        ][:MAX_GREP_FILES]
        hits: list[str] = []
        for path in candidates:
            content = self.read(path) or ""
            for n, line in enumerate(content.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{path}:{n}: {line.strip()[:200]}")
                    if len(hits) >= MAX_GREP_HITS:
                        return "\n".join(hits) + "\n... (more matches omitted)"
        return "\n".join(hits) or "No matches."

    def get_commit_diff(self) -> str:
        """Show the diff introduced by the failing commit."""
        self.calls.append("get_commit_diff")
        try:
            return _truncate(self.provider.get_commit_diff(self.repo, self.ref)) or "Empty diff."
        except Exception as exc:
            return f"Could not load the commit diff: {exc}"

    def diff_since_last_green(self) -> str:
        """Show everything that changed since the last successful run of this workflow."""
        self.calls.append("diff_since_last_green")
        if not self.base_ref:
            return "No earlier successful run found for this workflow and branch."
        try:
            return _truncate(self.provider.compare(self.repo, self.base_ref, self.ref)) or "No changes."
        except Exception as exc:
            return f"Could not compare: {exc}"

    def read_log_lines(self, start_line: int, end_line: int) -> str:
        """Read more of the (redacted) job log by line number, when the excerpt is not enough."""
        self.calls.append(f"read_log_lines {start_line}-{end_line}")
        text = read_log(self.log_path) if self.log_path else None
        if text is None:
            return "The full log is not available."
        lines = text.splitlines()
        start, end = max(1, start_line), min(len(lines), end_line, start_line + 300)
        return _numbered("\n".join(lines[start - 1 : end]), start)

    def search_similar_incidents(self, query: str) -> str:
        """Find past CI failures similar to `query` (an error message or a short description), with their
        root cause, fix and whether a human accepted it."""
        self.calls.append(f"search_similar_incidents {query[:80]}")
        if self.similar is None:
            return "Incident history is not available."
        try:
            return self.similar(query)
        except Exception as exc:
            return f"Search failed: {exc}"

    def as_langchain_tools(self) -> list[BaseTool]:
        fns: list[Callable[..., str]] = [
            self.read_file,
            self.list_files,
            self.grep,
            self.get_commit_diff,
            self.diff_since_last_green,
            self.read_log_lines,
        ]
        if self.similar is not None:
            fns.append(self.search_similar_incidents)
        return [StructuredTool.from_function(fn) for fn in fns]
