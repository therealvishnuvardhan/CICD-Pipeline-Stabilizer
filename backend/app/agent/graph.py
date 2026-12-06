"""The diagnosis-and-patch agent as a LangGraph state graph.

    START -> classify -> (infra / flaky / no code change) -> recommend ------------------> END
                      -> investigate (tool loop) -> generate_patch <-> check_patch (retry) -> END

Phase 3 adds a human_review interrupt and create_pr after check_patch.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph

from app.agent import prompts
from app.agent.patching import PatchError, apply_edits
from app.agent.schemas import Classification, Diagnosis, PatchPlan, Recommendation
from app.agent.tools import RepoTools
from app.config import get_settings
from app.llm.runtime import AgentLLM

Reporter = Callable[[str, str], None]  # (node, message) -> None


class AgentState(TypedDict, total=False):
    # input
    incident_id: str
    repo: str
    commit_sha: str
    branch: str | None
    workflow_name: str
    workflow_path: str | None
    job_name: str
    step_name: str | None
    primary_error: str | None
    category_hint: str | None
    log_excerpt: str
    workflow_file: str | None
    commit_diff: str | None
    # output
    classification: dict[str, Any]
    recommendation: dict[str, Any]
    diagnosis: dict[str, Any]
    plan: dict[str, Any]
    patch: dict[str, Any] | None
    patch_error: str | None
    attempts: int
    tool_calls: list[str]


@dataclass
class AgentDeps:
    llm: AgentLLM
    tools: RepoTools
    report: Reporter


def _messages(prompt: str) -> list[BaseMessage]:
    return [SystemMessage(prompts.SYSTEM), HumanMessage(prompt)]


def build_graph(deps: AgentDeps) -> Any:
    settings = get_settings()
    llm, tools, report = deps.llm, deps.tools, deps.report

    def classify(state: AgentState) -> AgentState:
        report("classify", "Classifying the failure")
        result = llm.structured(
            Classification,
            _messages(
                prompts.CLASSIFY.format(
                    category_guide=prompts.CATEGORY_GUIDE, context=prompts.failure_context(dict(state))
                )
            ),
            tier="fast",
        )
        report("classify", f"{result.category} ({result.confidence:.0%}): {result.summary}")
        return {"classification": result.model_dump()}

    def route(state: AgentState) -> Literal["recommend", "investigate"]:
        c = state["classification"]
        if c["category"] in {"infra", "flaky_test"} or not c["needs_code_change"]:
            return "recommend"
        return "investigate"

    def recommend(state: AgentState) -> AgentState:
        report("recommend", "No code change needed; writing a recommendation")
        c = state["classification"]
        result = llm.structured(
            Recommendation,
            _messages(
                prompts.RECOMMEND.format(
                    category=c["category"], summary=c["summary"], context=prompts.failure_context(dict(state))
                )
            ),
            tier="fast",
        )
        return {"recommendation": result.model_dump(), "patch": None}

    def investigate(state: AgentState) -> AgentState:
        c = state["classification"]
        report("investigate", "Reading the repository to find the root cause")
        lc_tools = {t.name: t for t in tools.as_langchain_tools()}
        messages: list[BaseMessage] = _messages(
            prompts.INVESTIGATE.format(
                category=c["category"],
                summary=c["summary"],
                max_calls=settings.agent_max_tool_calls,
                context=prompts.failure_context(dict(state)),
            )
        )
        calls = 0
        while calls < settings.agent_max_tool_calls:
            reply: AIMessage = llm.tool_step(messages, list(lc_tools.values()), tier="fast")
            messages.append(reply)
            if not reply.tool_calls:
                break
            for call in reply.tool_calls:
                calls += 1
                tool = lc_tools.get(call["name"])
                output = tool.invoke(call["args"]) if tool else f"Unknown tool {call['name']}"
                report("investigate", f"{call['name']}({', '.join(f'{v}' for v in call['args'].values())})")
                messages.append(ToolMessage(content=str(output), tool_call_id=call["id"] or call["name"]))
        messages.append(HumanMessage(prompts.DIAGNOSE))
        diagnosis = llm.structured(Diagnosis, messages, tier="fast")
        report("investigate", f"Root cause: {diagnosis.root_cause}")
        return {"diagnosis": diagnosis.model_dump(), "tool_calls": list(tools.calls)}

    def _file_block(paths: list[str]) -> tuple[str, dict[str, str | None]]:
        originals: dict[str, str | None] = {}
        blocks = []
        for path in paths:
            content = tools.read(path)
            originals[path.strip().lstrip("/")] = content
            body = "DOES NOT EXIST" if content is None else content[:30_000]
            blocks.append(f"--- {path} ---\n{body}")
        return "\n\n".join(blocks), originals

    def generate_patch(state: AgentState) -> AgentState:
        attempts = state.get("attempts", 0) + 1
        report("generate_patch", f"Writing the patch (attempt {attempts})")
        d = state["diagnosis"]
        files_text, _ = _file_block(d["files_to_change"])
        messages = _messages(
            prompts.PATCH.format(
                root_cause=d["root_cause"],
                fix_strategy=d["fix_strategy"],
                files=files_text,
                context=prompts.failure_context(dict(state)),
            )
        )
        if state.get("patch_error") and state.get("plan"):
            messages.append(AIMessage(content=PatchPlan.model_validate(state["plan"]).model_dump_json()))
            messages.append(HumanMessage(prompts.PATCH_RETRY.format(error=state["patch_error"])))
        plan = llm.structured(PatchPlan, messages, tier="smart")
        return {"plan": plan.model_dump(), "attempts": attempts, "patch_error": None}

    def check_patch(state: AgentState) -> AgentState:
        plan = PatchPlan.model_validate(state["plan"])
        paths = list(dict.fromkeys(e.path.strip().lstrip("/") for e in plan.edits))
        _, originals = _file_block(paths)
        try:
            result = apply_edits(plan, originals, settings.patch_max_files, settings.patch_max_changed_lines)
        except PatchError as exc:
            report("check_patch", f"Patch does not apply: {exc}")
            return {"patch_error": str(exc), "patch": None}
        report(
            "check_patch", f"Patch applies cleanly: {len(result.files_changed)} file(s), {result.changed_lines} lines"
        )
        return {
            "patch": {
                "diff": result.diff,
                "files_changed": result.files_changed,
                "risk_level": result.risk_level,
                "notes": result.notes,
                "explanation": plan.explanation,
                "test_plan": plan.test_plan,
            },
            "patch_error": None,
        }

    def after_check(state: AgentState) -> Literal["generate_patch", "__end__"]:
        if state.get("patch_error") and state.get("attempts", 0) < settings.agent_max_patch_attempts:
            return "generate_patch"
        return "__end__"

    g = StateGraph(AgentState)
    g.add_node("classify", classify)
    g.add_node("recommend", recommend)
    g.add_node("investigate", investigate)
    g.add_node("generate_patch", generate_patch)
    g.add_node("check_patch", check_patch)
    g.add_edge(START, "classify")
    g.add_conditional_edges("classify", route, ["recommend", "investigate"])
    g.add_edge("recommend", END)
    g.add_edge("investigate", "generate_patch")
    g.add_edge("generate_patch", "check_patch")
    g.add_conditional_edges("check_patch", after_check, ["generate_patch", END])
    return g
