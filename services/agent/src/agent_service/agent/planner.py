"""The planner: an AI model that plans the message and proposes the next move (job "planner").

LLMPlanner implements the Planner port. Each ask it receives an AgentView (built by code, personal values hidden:
no phone, email, card or address), shows it to the model as sections (customer message, recent history, what the reader
understood, what is verified, the plan, the moves already made with their results, the tools), and parses the answer
{"plan": [...], "move": {...}} into a MoveProposal. The plan and the move come from the one model call, so a simple
message costs a single ask. Tool results are shown inside <tool_result> tags as data. An answer that cannot be used is
asked for once more with the problem named; after that the picker raises, and the loop falls back to the usual stages.

The model only proposes. Whether a move runs is decided by code (agent_loop.check_move, agent_reads).
"""

import json
from typing import Any

from pydantic import ValidationError

from agent_service.domain.agent import (
    AgentPlan,
    AgentStepRecord,
    AgentView,
    MoveProposal,
    PlanStep,
    ToolMenuEntry,
    parse_move,
)
from agent_service.observability import get_langfuse, get_logger, mask_pii
from agent_service.ports import LLMClient
from agent_service.understanding.ai_reader import PromptTemplate, Structural, frame_safe

log = get_logger(__name__)
PROMPT = "planner_v1"
SCHEMA_HINT = {"plan": [{"text": "step", "status": "open|done|dropped"}], "move": {"kind": "reply"}}
MAX_RESULT_SHOWN = 1200


class UnusableAnswer(ValueError):
    """The model's answer is not a plan and a move of the menu."""


def _plan_of(raw: Any) -> AgentPlan | None:
    """The plan the model gave: a list of steps (text, or {text, status}); None when it gave none."""
    if raw is None or raw == []:
        return None
    if not isinstance(raw, list):
        raise UnusableAnswer("plan must be a list of steps")
    steps = [PlanStep(text=item) if isinstance(item, str) else PlanStep.model_validate(item) for item in raw]
    return AgentPlan(steps=steps)  # at most five (AgentPlan checks); the revision is set when the loop saves it


def parse_answer(data: dict[str, Any]) -> MoveProposal:
    """The model's JSON as a proposal, or UnusableAnswer / pydantic's ValidationError saying what is wrong."""
    if not isinstance(data.get("move"), dict):
        raise UnusableAnswer('the answer needs a "move" object')
    return MoveProposal(plan=_plan_of(data.get("plan")), move=parse_move(data["move"]))


def _move_line(number: int, record: AgentStepRecord, tags: frozenset[str]) -> str:
    # The move and its result are attacker-influenced (a model, an upstream error body): escape them against this
    # prompt's own tags BEFORE placing the <tool_result> wrapper, which the renderer must leave alone.
    shown = frame_safe(json.dumps(record.move, ensure_ascii=False), tags)
    refused = [c.reason for c in record.checks if not c.passed]
    outcome = frame_safe(f"REFUSED by code: {'; '.join(refused)}" if refused else "worked", tags)
    result = frame_safe(record.result[:MAX_RESULT_SHOWN], tags)
    return f"{number}. {shown} -> {outcome}\n<tool_result>{result}</tool_result>"


def _tool_entry(tool: ToolMenuEntry, show_domain: bool) -> dict[str, Any]:
    """One menu entry as the planner sees it; the domain label appears only when tool search is on."""
    entry: dict[str, Any] = {
        "name": tool.name,
        "kind": tool.kind,
        "description": tool.description,
        "arguments": tool.arguments,
    }
    if show_domain:
        entry["domain"] = tool.domain
    return entry


class LLMPlanner:
    def __init__(self, llm: LLMClient, prompt: PromptTemplate | None = None) -> None:
        self._llm = llm
        self._prompt = prompt or PromptTemplate.load(PROMPT)

    @property
    def prompt_version(self) -> str:
        return self._prompt.version

    def user_prompt(self, view: AgentView) -> str:
        """The sections of the ask. Everything in them was built by code and has personal values hidden."""
        reading = {
            "language": view.language,
            "intents": view.intents,
            "details": view.entities,
            "frustration": view.frustration,
        }
        verified = {
            "customer_verified": view.identity_verified,
            "customer_id": view.customer_id,
            "orders_read": [o.model_dump(exclude_none=True) for o in view.orders],
            "order_numbers_known": view.known_order_ids,
            "policy_passages_found": [p.model_dump() for p in view.passages],
            "no_evidence_count": view.no_evidence_count,
            "questions_asked": view.questions_asked,
            "frustration_strikes": view.frustration_strikes,
            "waiting_for": view.pending,
            "active_request": view.active_request,
            "requests_so_far": view.requests_so_far,
            "details_the_customer_already_gave": view.details_given,
        }
        if view.told_already:
            verified["already_told_to_the_customer_this_turn"] = view.told_already
        if view.refused:
            verified["last_move_refused_because"] = view.refused
        tools = [_tool_entry(t, view.tool_search) for t in view.tools]
        actions = [{"intent": a.intent, "description": a.description} for a in view.actions]
        payload: dict[str, Any] = {"read_and_write_tools": tools, "action_intents": actions}
        if view.tool_search:
            payload.update(tool_search=True, domains=list(view.domains))
        plan = json.dumps(view.plan.model_dump(), ensure_ascii=False) if view.plan else "(no plan yet)"
        moves = (
            "\n".join(_move_line(i, r, self._prompt.tags) for i, r in enumerate(view.moves, start=1)) or "(none yet)"
        )
        return self._prompt.render_user(
            locale=view.locale,
            message=view.message,
            history="\n".join(view.history) or "(no earlier messages)",
            reading=json.dumps(reading, ensure_ascii=False),
            verified=json.dumps(verified, ensure_ascii=False),
            plan=plan,
            moves=Structural(moves),
            tools=json.dumps(payload, ensure_ascii=False),
        )

    async def next_move(self, view: AgentView) -> MoveProposal:
        user = self.user_prompt(view)
        problem = ""

        langfuse = get_langfuse()
        span = None
        if langfuse is not None:
            try:
                span = langfuse.span(
                    name="planner_next_move",
                    metadata={
                        "locale": view.locale,
                        "active_request": view.active_request,
                        "moves_so_far": len(view.moves),
                    },
                    input={
                        "message": mask_pii(view.message),
                        "plan_status": view.plan.model_dump() if view.plan else None,
                    },
                )
            except Exception:
                pass

        try:
            for _ in range(2):  # one repair attempt, then the loop falls back
                ask = user if not problem else f"{user}\n\nYour last answer was not usable ({problem}). Answer again."
                data = await self._llm.complete_json(system=self._prompt.system, user=ask, schema_hint=SCHEMA_HINT)
                try:
                    result = parse_answer(data)
                    if span is not None:
                        try:
                            move = result.move
                            kind = move.get("kind") if isinstance(move, dict) else type(move).__name__
                            span.end(output={"move_kind": kind})
                        except Exception:
                            pass
                    return result
                except (UnusableAnswer, ValidationError, ValueError) as exc:
                    problem = str(exc).splitlines()[0][:200]
                    log.warning("planner_answer_unusable", problem=problem)

            if span is not None:
                try:
                    span.end(level="ERROR", status_message=f"unusable after repair: {problem}")
                except Exception:
                    pass
            raise UnusableAnswer(problem)
        except Exception as exc:
            if span is not None:
                try:
                    span.end(level="ERROR", status_message=str(exc))
                except Exception:
                    pass
            raise
