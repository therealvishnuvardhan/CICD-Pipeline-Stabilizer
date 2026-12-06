"""Structured outputs for every LLM call. The model must answer in these shapes."""

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "code_bug", "flaky_test", "dependency", "pipeline_config", "lint", "infra", "build_tooling", "unknown"
]


class Classification(BaseModel):
    category: Category = Field(description="The failure category that best explains the error.")
    confidence: float = Field(ge=0, le=1, description="How sure you are, from 0 to 1.")
    summary: str = Field(description="One sentence: what failed and why, in plain language.")
    needs_code_change: bool = Field(
        description="True if a change to files in the repository (code, tests, config, workflow, dependencies) "
        "would fix it. False for transient infrastructure problems or anything a re-run would fix."
    )


class Recommendation(BaseModel):
    root_cause: str = Field(description="Two to four sentences explaining the root cause.")
    evidence: list[str] = Field(description="Log lines or facts that support the root cause, quoted briefly.")
    suggested_action: str = Field(description="What a developer should do, e.g. re-run the job or raise a limit.")


class Diagnosis(BaseModel):
    root_cause: str = Field(description="Two to four sentences explaining the root cause.")
    evidence: list[str] = Field(description="Log lines, code lines or diff hunks that support the root cause.")
    files_to_change: list[str] = Field(description="Repository-relative paths of the files the fix should edit.")
    fix_strategy: str = Field(description="The minimal change that fixes the failure, described in words.")
    suggested_action: str = Field(description="One sentence for the developer, e.g. 'Fix the expected value'.")


class FileEdit(BaseModel):
    path: str = Field(description="Repository-relative file path.")
    search: str = Field(
        description="Exact text copied from the current file that will be replaced. Must match exactly once, "
        "including indentation. Include a few surrounding lines to make it unique. Empty only when creating a "
        "new file."
    )
    replace: str = Field(description="The text that replaces `search`.")


class PatchPlan(BaseModel):
    explanation: str = Field(description="Why this change fixes the failure, in two or three sentences.")
    edits: list[FileEdit] = Field(description="The edits, smallest possible. No unrelated changes.")
    risk_level: Literal["low", "medium", "high"] = Field(
        description="low: tests, lint, version pins; medium: application logic; high: CI, deploy, security."
    )
    test_plan: str = Field(description="How to confirm the fix, e.g. the command that should now pass.")
