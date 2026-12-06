"""Optional LangSmith tracing of agent runs.

LangChain and LangGraph trace to LangSmith on their own when LANGSMITH_TRACING=true and
LANGSMITH_API_KEY are in the process environment. Docker passes .env through, but scripts run on
the host read .env only into Settings, so configure_tracing() copies the values across.

Traces contain the prompts: redacted log excerpts and the repository code the agent read.
"""

import os
from typing import Any

from app.config import get_settings


def tracing_enabled() -> bool:
    s = get_settings()
    return bool(s.langsmith_tracing and s.langsmith_api_key and s.langsmith_api_key.get_secret_value())


def configure_tracing() -> None:
    s = get_settings()
    if not tracing_enabled():
        os.environ["LANGSMITH_TRACING"] = "false"
        return
    assert s.langsmith_api_key is not None
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = s.langsmith_api_key.get_secret_value()
    os.environ["LANGSMITH_PROJECT"] = s.langsmith_project
    if s.langsmith_endpoint:
        os.environ["LANGSMITH_ENDPOINT"] = s.langsmith_endpoint


def run_config(thread_id: str, incident_id: str, repo: str, phase: str) -> dict[str, Any]:
    """LangGraph run config. The metadata lets you filter LangSmith traces by incident or repository,
    and `thread_id` groups an analysis and its later review steps into one LangSmith thread."""
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 40,
        "run_name": f"stabilizer.{phase}",
        "tags": ["ci-stabilizer", phase],
        "metadata": {"incident_id": incident_id, "repo": repo, "thread_id": thread_id},
    }
