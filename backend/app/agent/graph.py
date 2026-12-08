"""The diagnosis-and-patch agent as a LangGraph state graph.

    START -> classify -> (infra / flaky / no code change) -> recommend -----------------------------> END
                      -> investigate (tool loop) -> generate_patch <-> check_patch <-> validate_patch
                                                         ^          (does it apply?)  (does CI pass now?)
                                         regenerate      |                  |
                                         (feedback)  human_review  <--------+  (interrupt: waits for the UI)
                                                         |  approve -> create_pr -> END
                                                         |  reject  -> END

generate_patch is retried (agent_max_patch_attempts in total) when the patch does not apply or when the
re-run failing step still fails; the new error is fed back to the model each time.

The graph pauses at human_review with its state checkpointed in Postgres; an API call resumes it
with the reviewer's decision, possibly days later and in another worker process.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent import prompts
from app.agent.patching import PatchError, apply_edits, build_patch
from app.agent.schemas import Classification, Diagnosis, PatchPlan, Recommendation
from app.agent.tools import RepoTools
from app.config import get_settings
from app.llm.runtime import AgentLLM
from app.sandbox import Validator

Reporter = Callable[[str, str], None]  # (node, message) -> None
# (state, files [{path, original, updated}], risk) -> {number, url, branch, base_branch, head_sha}
PROpener = Callable[[dict[str, Any], list[dict[str, Any]], str], dict[str, Any]]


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
    run_id: int
    run_url: str | None
    base_branch: str  # the PR targets this branch (where the failure happened)
    past_fixes: str | None  # Phase 5: accepted fixes of similar past incidents (few-shot examples)
    known_flaky: str | None  # Phase 5: failing tests that passed on a re-run of the same commit before
    # output
    classification: dict[str, Any]
    recommendation: dict[str, Any]
    diagnosis: dict[str, Any]
    plan: dict[str, Any]
    patch: dict[str, Any] | None
    patch_error: str | None
    attempts: int
    tool_calls: list[str]
    # human review (Phase 3)
    review: dict[str, Any]  # {decision, feedback, files, actor}
    feedback: str | None
    pr: dict[str, Any] | None


@dataclass
class AgentDeps:
    llm: AgentLLM
    tools: RepoTools
    report: Reporter
    open_pr: PROpener | None = None
    validate: Validator | None = None  # Phase 4: sandbox / CI validation; None = only check the patch applies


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
                try:
                    output = tool.invoke(call["args"]) if tool else f"Unknown tool {call['name']}"
                except Exception as exc:  # a broken tool call is information for the model, not a crash
                    output = f"Tool error: {type(exc).__name__}: {exc}"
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
        if state.get("feedback"):
            previous = (state.get("patch") or {}).get("diff") or "(no patch could be applied)"
            messages.append(HumanMessage(prompts.PATCH_FEEDBACK.format(diff=previous, feedback=state["feedback"])))
        validation = (state.get("patch") or {}).get("validation") or {}
        if state.get("patch_error") and state.get("plan"):
            messages.append(AIMessage(content=PatchPlan.model_validate(state["plan"]).model_dump_json()))
            messages.append(HumanMessage(prompts.PATCH_RETRY.format(error=state["patch_error"])))
        elif validation.get("status") == "failed" and state.get("plan"):
            messages.append(AIMessage(content=PatchPlan.model_validate(state["plan"]).model_dump_json()))
            messages.append(
                HumanMessage(
                    prompts.PATCH_VALIDATION_RETRY.format(
                        summary=validation.get("summary", ""), output=validation.get("output") or "(no output)"
                    )
                )
            )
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
            # Keep an earlier patch that applied (but failed validation): better than nothing for review.
            return {"patch_error": str(exc), "patch": state.get("patch")}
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
                "files": result.files,
            },
            "patch_error": None,
        }

    def after_check(state: AgentState) -> Literal["generate_patch", "validate_patch", "human_review"]:
        if state.get("patch_error"):
            return "generate_patch" if state.get("attempts", 0) < settings.agent_max_patch_attempts else "human_review"
        return "validate_patch" if deps.validate and state.get("patch") else "human_review"

    def validate_patch(state: AgentState) -> AgentState:
        assert deps.validate is not None
        patch = dict(state["patch"] or {})
        report("validate_patch", "Re-running the failing CI step with the patch applied")
        result = deps.validate(dict(state), patch["files"])
        report("validate_patch", result.summary)
        return {"patch": {**patch, "validation": result.as_dict()}}

    def after_validate(state: AgentState) -> Literal["generate_patch", "human_review"]:
        status = ((state.get("patch") or {}).get("validation") or {}).get("status")
        if status == "failed" and state.get("attempts", 0) < settings.agent_max_patch_attempts:
            return "generate_patch"
        return "human_review"

    def human_review(state: AgentState) -> AgentState:
        # Pauses the graph. The value passed to Command(resume=...) is returned here when resumed.
        review: dict[str, Any] = interrupt(
            {"incident_id": state.get("incident_id"), "has_patch": bool(state.get("patch"))}
        )
        update: AgentState = {"review": review}
        if review.get("decision") == "regenerate":
            report("human_review", f"Reviewer asked for changes: {review.get('feedback') or '(no comment)'}")
            update.update({"feedback": review.get("feedback"), "attempts": 0, "patch_error": None})
        else:
            report("human_review", f"Reviewer decision: {review.get('decision')} by {review.get('actor')}")
        return update

    def after_review(state: AgentState) -> Literal["create_pr", "generate_patch", "__end__"]:
        decision = state.get("review", {}).get("decision")
        if decision == "approve" and state.get("patch"):
            return "create_pr"
        if decision == "regenerate":
            return "generate_patch"
        return "__end__"

    def create_pr(state: AgentState) -> AgentState:
        if deps.open_pr is None:
            raise RuntimeError("No pull request opener configured")
        patch = state["patch"] or {}
        files = patch["files"]
        risk = patch["risk_level"]
        edited = state["review"].get("files")
        if edited:  # the reviewer changed the patch in the UI: re-check policy on the edited contents
            originals = {f["path"]: f["original"] for f in files}
            result = build_patch(originals, edited, risk, settings.patch_max_files, settings.patch_max_changed_lines)
            files, risk = result.files, result.risk_level
        report("create_pr", f"Creating a branch and pull request ({len(files)} file(s))")
        pr = deps.open_pr(dict(state), files, risk)
        report("create_pr", f"Opened pull request #{pr['number']}")
        return {"pr": {**pr, "files": files, "risk_level": risk}}

    g = StateGraph(AgentState)
    g.add_node("classify", classify)
    g.add_node("recommend", recommend)
    g.add_node("investigate", investigate)
    g.add_node("generate_patch", generate_patch)
    g.add_node("check_patch", check_patch)
    g.add_node("validate_patch", validate_patch)
    g.add_node("human_review", human_review)
    g.add_node("create_pr", create_pr)
    g.add_edge(START, "classify")
    g.add_conditional_edges("classify", route, ["recommend", "investigate"])
    g.add_edge("recommend", END)
    g.add_edge("investigate", "generate_patch")
    g.add_edge("generate_patch", "check_patch")
    g.add_conditional_edges("check_patch", after_check, ["generate_patch", "validate_patch", "human_review"])
    g.add_conditional_edges("validate_patch", after_validate, ["generate_patch", "human_review"])
    g.add_conditional_edges("human_review", after_review, ["create_pr", "generate_patch", END])
    g.add_edge("create_pr", END)
    return g
