"""One turn, as an explicit pipeline of stages, each recorded in the trace with its duration.

load -> handed_off_check -> understand -> risk_screen -> human_request -> pending_confirmation -> disambiguate
-> merge -> frustration -> plan -> handler -> queue -> handoff -> finish

A stage that runs after a decision was made is recorded as skipped (handoff runs only for a handoff decision, finish
always runs). finish composes the reply in the customer's locale, validates the trace, and saves session and trace.
"""

import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agent_service.agent import escalation
from agent_service.agent.loop import AgentFallback, run_agent
from agent_service.agent.proposals import settle_waiting
from agent_service.agent.reads import remember_order_ids
from agent_service.domain.agent import AgentPlan, PlanStep
from agent_service.domain.decision import Decision
from agent_service.domain.reply import AgentReply
from agent_service.domain.session import Message, SessionState
from agent_service.domain.tenant import TenantConfig
from agent_service.domain.trace import DecisionTrace, ProposalRecord, TraceStep, record_problems
from agent_service.domain.understanding import Language, Locale, NLUResult
from agent_service.handoff.redaction import redact, redact_mapping, redact_value
from agent_service.observability import ai_events, get_logger, turn_context
from agent_service.replies.composer import default_composer
from agent_service.replies.rewrite import REWRITABLE
from agent_service.replies.writer import WRITABLE, plan_of
from agent_service.turn import stages
from agent_service.turn.context import Deps, StageFn, Step, TurnContext, locale_of
from agent_service.turn.shadow import run_shadow
from agent_service.turn.versions import base_versions

log = get_logger(__name__)


@dataclass(frozen=True)
class Stage:
    name: str
    run: StageFn
    skip_when_decided: bool = True  # recorded as skipped once a decision exists
    only_when_handoff: bool = False  # runs only if the decision is a handoff


STAGES: tuple[Stage, ...] = (
    Stage("handed_off_check", stages.handed_off_check, skip_when_decided=False),
    Stage("understand", stages.understand),
    Stage("risk_screen", stages.risk_screen),
    Stage("human_request", stages.human_request),
    Stage("pending_confirmation", stages.pending_confirmation),
    Stage("disambiguate", stages.disambiguate),
    Stage("merge", stages.merge),
    Stage("frustration", stages.frustration),
    Stage("plan", stages.plan),
    Stage("handler", stages.handler),
    Stage("queue", stages.queue, skip_when_decided=False),
    Stage("handoff", stages.handoff, skip_when_decided=False, only_when_handoff=True),
)


# Agent mode: the front stages run as always, the middle (disambiguate ... queue) becomes the one "agent" stage,
# and handoff and finish stay. If the agent loop gives up, the middle stages run from their start (see agent_loop).
FRONT_STAGES = STAGES[:5]
MIDDLE_STAGES = STAGES[5:11]
HANDOFF_STAGE = STAGES[11]
assert [s.name for s in MIDDLE_STAGES][0] == "disambiguate" and HANDOFF_STAGE.name == "handoff"


async def agent_stage(ctx: TurnContext) -> str:
    """Work the message as agent moves. On a fallback the saved plan is put back and ctx.fallback_reason is set."""
    session = ctx.session
    if session.pending_action_id is None:
        settle_waiting(ctx, "dropped")  # no confirmation is pending any more: a step that waited for one is over
    stages.store_details(ctx)  # what the customer told us is kept, as the usual merge stage would
    if ctx.understanding is not None:
        stated = ctx.understanding.entities.get("order_ids") or ctx.understanding.entities.get("order_id") or ""
        remember_order_ids(session, [i for i in stated.split(",") if i])
    if session.awaiting == "order_choice" and session.order_choices:
        stages.resolve_order_choice(ctx)  # "the second" picks one of the orders that were offered
    if session.awaiting == "intent_choice" and len(session.choice_options) == 2:
        stages.resolve_intent_choice(ctx)  # "the second" picks one of the two requests that were offered
    if (small_talk := stages.small_talk_only(ctx)) is not None:  # a greeting or thanks: no planner call
        ctx.plan = small_talk
        ctx.step = await ctx.deps.handlers.get("smalltalk", stages.placeholder_handler)(ctx, small_talk)
        ctx.versions["agent"] = "skipped: small talk"
        return "small talk answered without the planner"
    version = getattr(ctx.deps.planner, "prompt_version", None)
    if version:
        ctx.versions["planner_prompt"] = str(version)
    before = (session.agent_plan, list(session.denied_actions), session.active_intent, dict(session.slots))
    counts = (session.frustration_strikes, session.agent_questions, session.clarifications, ctx.apologise)
    escalation.note_turn_start(ctx)
    for candidate in ctx.understanding.intents if ctx.understanding else ():
        if candidate.name not in session.intents_seen:
            session.intents_seen.append(candidate.name)  # what the customer asked for, as the usual plan stage keeps it
    earlier_before = list(ctx.earlier)
    try:
        ctx.step = await run_agent(ctx)
        escalation.note_turn_end(ctx, ctx.step)
    except AgentFallback as fallback:
        session.agent_plan, denied, session.active_intent, slots = before
        session.denied_actions[:] = (
            denied  # a refusal the loop recorded must not count when the usual stages start over
        )
        session.slots.clear()
        session.slots.update(slots)
        session.frustration_strikes, session.agent_questions, session.clarifications, ctx.apologise = counts
        ctx.agent_outcomes.clear()
        ctx.earlier[:] = earlier_before
        if ctx.resumed is not None:  # the yes was already answered: that stays the answer
            ctx.earlier.remove(ctx.resumed)
            ctx.step = ctx.resumed
        session.agent_pending = None
        ctx.plan = None
        ctx.fallback_reason = fallback.reason
        return f"fell back to the usual stages: {fallback.reason}"
    kinds = ", ".join(str(r.move.get("kind")) for r in ctx.agent_steps)
    return f"{len(ctx.agent_steps)} move(s): {kinds}"


AGENT_STAGE = Stage("agent", agent_stage)


def resume_plan_after_confirmation(ctx: TurnContext) -> None:
    """The customer said yes and the action ran (or said no): if the saved plan still has open steps, the agent goes on
    with them in this same turn, and the action's result is told in front of what comes next."""
    step = ctx.step
    if step is None or not ctx.proposal_ids or ctx.agent_steps:
        return  # nothing was settled by a confirmation in this turn
    if step.decision is Decision.EXECUTE or step.reply_key in ("action_failed", "action_cancelled"):
        settle_waiting(ctx, "done" if step.decision is Decision.EXECUTE else "dropped")
    plan = ctx.session.agent_plan
    if step.decision in (Decision.EXECUTE, Decision.REFUSE, Decision.ANSWER) and plan is not None and plan.open_steps:
        ctx.earlier.append(step)
        ctx.resumed = step
        ctx.step = None


async def shadow_stage(ctx: TurnContext) -> str:
    """Shadow mode: ask the planner for its first move on a copy; the real turn goes on untouched."""
    return await run_shadow(ctx)


SHADOW_STAGE = Stage("shadow", shadow_stage)
SHADOW_STAGES: tuple[Stage, ...] = (*STAGES[:5], SHADOW_STAGE, *STAGES[5:])


def agent_flow(ctx: TurnContext) -> str:
    """How this turn runs: "agent" (the loop works it), "shadow" (the usual flow answers, the agent only watches) or
    "usual". The mode is the tenant's, else the service's; the agent and its shadow need a planner (a model for the
    planner job): without one the usual flow runs and the trace says so."""
    ctx.agent_mode = ctx.tenant.agent_mode or ctx.deps.agent_mode
    if ctx.agent_mode not in ("on", "shadow"):
        return "usual"
    if ctx.deps.planner is None:
        ctx.versions["agent"] = "unavailable: no model"
        return "usual"
    return "agent" if ctx.agent_mode == "on" else "shadow"


async def run_stage(ctx: TurnContext, stage: Stage) -> None:
    started = time.perf_counter()
    decided = ctx.step is not None
    if stage.only_when_handoff:
        skip = not (decided and ctx.step is not None and ctx.step.decision is Decision.HANDOFF and not ctx.human_owned)
    else:
        skip = stage.skip_when_decided and decided
    if skip:
        why = "already decided" if decided else "nothing to do"
        ctx.steps.append(TraceStep(stage=stage.name, status="skipped", duration_ms=0.0, detail=why))
        return
    detail = await stage.run(ctx)
    ctx.steps.append(
        TraceStep(stage=stage.name, status="ok", duration_ms=(time.perf_counter() - started) * 1000, detail=detail)
    )


async def say_step(ctx: TurnContext, step: Step, locale: Locale) -> str:
    """One step's reply: the template, optionally reworded by the AI model (only if the fact check passes), then the
    policy passages appended verbatim. The passages are added after the rewrite, so the model never sees them."""
    composer = default_composer()
    text = step.text if step.text is not None else composer.t(locale, step.reply_key, **step.values)
    writer = ctx.deps.writer if ctx.agent_mode != "off" else None  # agent off keeps the old rewriter
    rewriter = ctx.deps.rewriter
    if writer is not None and step.text is None and step.decision in WRITABLE and not step.silent:
        started = time.perf_counter()
        recent = ctx.session.history[-6:]
        written = await writer.write(
            plan_of(step),
            text,
            locale,
            message=ctx.text,
            history="\n".join(f"{m.role}: {m.text}" for m in recent),
            shop=ctx.tenant.display_name,
            passages=step.passages,
        )
        elapsed = (time.perf_counter() - started) * 1000
        ctx.steps.append(TraceStep(stage="write", status=written.status, duration_ms=elapsed, detail=written.detail))
        ctx.versions["writer_prompt"] = writer.prompt_version
        if getattr(writer, "writes_egyptian", lambda _locale: False)(locale):
            ctx.versions["writer_model"] = "egyptian"
        if written.review:
            ctx.steps.append(
                TraceStep(stage="review", status=written.review.split(":")[0], duration_ms=0.001, detail=written.review)
            )
            ctx.versions["reviewer_prompt"] = getattr(writer, "reviewer_version", None) or "unknown"
        text = written.text
    elif (
        step.text is not None
        and step.knowledge
        and ctx.deps.reviewer is not None
        and step.decision in WRITABLE
        and not step.silent
    ):
        # a policy answer worded by the knowledge agent: the reviewer checks it against the passages it relies on
        started = time.perf_counter()
        verdict = await ctx.deps.reviewer.review_reply(plan_of(step), step.text, ctx.text, step.passages)
        note = "failed" if verdict.failed else ("ok" if verdict.ok else f"blocked: {verdict.detail}")
        ctx.steps.append(
            TraceStep(
                stage="review",
                status=note.split(":")[0],
                duration_ms=(time.perf_counter() - started) * 1000,
                detail=note,
            )
        )
        ctx.versions["reviewer_prompt"] = ctx.deps.reviewer.prompt_version
        if not verdict.ok:  # fail closed: the passages are quoted word for word instead
            text = composer.t(locale, step.reply_key, **step.values)
    elif rewriter is not None and step.text is None and step.decision in REWRITABLE and not step.silent:
        started = time.perf_counter()
        recent = ctx.session.history[-6:]
        result = await rewriter.reword(
            text,
            locale,
            {k: str(v) for k, v in step.values.items()},
            message=ctx.text,
            decision=step.decision,
            history="\n".join(f"{m.role}: {m.text}" for m in recent),
        )
        elapsed = (time.perf_counter() - started) * 1000
        ctx.steps.append(TraceStep(stage="rewrite", status=result.status, duration_ms=elapsed, detail=result.detail))
        ctx.versions["rewrite_prompt"] = getattr(rewriter, "prompt_version", "unknown")
        text = result.text
    if step.passages and asked_about_policy(step):
        text = f"{text}\n\n{composer.passage_block(step.passages)}"
    return text  # passages nobody asked for are not in the customer's text: see policy_quotes


async def compose(ctx: TurnContext, locale: Locale) -> str:
    """The replies of every completed step and the final one, joined, in the customer's locale."""
    assert ctx.step is not None
    parts = [*ctx.earlier, ctx.step]
    texts = [await say_step(ctx, s, locale) for s in parts if not s.silent]
    if ctx.override_notice and ctx.step.decision is not Decision.HANDOFF and not ctx.step.silent:
        texts.insert(0, default_composer().t(locale, "override_notice"))  # a fixed sentence: never reworded
    if ctx.apologise and ctx.step.decision is not Decision.HANDOFF and not ctx.step.silent:
        texts.insert(0, default_composer().t(locale, "frustration_ack"))  # a fixed sentence: never reworded
    return "\n\n".join(texts)


def asked_about_policy(step: Step) -> bool:
    """The step answers a policy question (asked directly or inside another request), so the quote is the answer."""
    return step.reply_key == "policy_answer"


def policy_quotes(ctx: TurnContext) -> tuple[str, ...]:
    """The policy passages used this turn that the customer did not ask about, word for word with their citation.
    For the human agent (developer view), never shown to the customer."""
    assert ctx.step is not None
    seen: dict[str, str] = {}
    for step in (*ctx.earlier, ctx.step):
        for p in () if asked_about_policy(step) else step.passages:
            seen.setdefault(p.citation, f"“{p.text}” [{p.citation}]")
    return tuple(seen.values())


def understanding_fields(result: NLUResult | None) -> dict[str, Any]:
    """What the trace records about how the message was read (details redacted)."""
    if result is None:
        return {}
    versions: dict[str, str] = {}
    if result.prompt_version:
        versions["prompt"] = result.prompt_version
    if result.method == "rules_fallback":
        if result.fallback_exception:
            versions["nlu_fallback_exception"] = result.fallback_exception
        if result.fallback_error_code:
            versions["nlu_fallback_error_code"] = result.fallback_error_code
    return {
        "language": result.language,
        "intents": result.intents,
        "entities": {key: str(redact_value(key, value)) for key, value in result.entities.items()},
        "nlu_method": result.method,
        "frustration": result.frustration,
        "versions": versions,
    }


async def _trim(ctx: TurnContext) -> None:
    """Keep the last history_max_turns messages; older ones are folded into history_summary."""
    session = ctx.session
    excess = len(session.history) - ctx.tenant.history_max_turns
    if excess > 0:
        folded = session.history[:excess]
        session.history_summary = await ctx.deps.summarizer.summarize(session, folded, ctx.tenant)
        del session.history[:excess]


def redacted_plan(plan: AgentPlan | None) -> AgentPlan | None:
    """The saved plan as the trace keeps it: personal values in the step texts hidden."""
    if plan is None:
        return None
    return AgentPlan(steps=[PlanStep(text=redact(s.text), status=s.status) for s in plan.steps], revision=plan.revision)


def log_turn_events(ctx: TurnContext, trace: DecisionTrace) -> None:
    """One log line per policy check, tool call and the end of the turn (ids and codes only, no message text)."""
    for entry in trace.policy:
        log.info(
            "policy_check", action=entry.action, decision=entry.decision, reason_code=entry.reason_code,
            policy_request_id=entry.request_id,
        )  # fmt: skip
    for call in trace.tool_calls:
        log.info(
            "tool_call", tool=call.tool, operation_kind=call.operation_kind, status=call.status,
            error_code=call.error_code, audit_id=call.audit_id, latency_ms=round(call.latency_ms, 1),
        )  # fmt: skip
    log.info(
        "turn_complete", decision=trace.decision.value,
        escalation_reason=trace.escalation_reason.value if trace.escalation_reason else None,
        intents=[i.name for i in trace.intents], latency_ms=round(trace.latency_ms, 1), error_count=len(trace.errors),
        handoff_case_id=trace.handoff_case_id,
    )  # fmt: skip


def note_ai_events(ctx: TurnContext, events: list[tuple[str, str, str]]) -> None:
    """Put on the trace which AI job could not be answered (the rules or the template were used) or used its backup
    model. A job that fell back is an error entry the AI-fallback alert counts; the backup model is only noted."""
    failed = [f"{role}: {detail}" for role, kind, detail in events if kind == "failed"]
    backups = [f"{role}: {detail}" for role, kind, detail in events if kind == "backup_model"]
    ctx.errors += [f"AI model fell back to the rules or template ({item})" for item in dict.fromkeys(failed)]
    if failed:
        ctx.versions["ai_fallback"] = "; ".join(dict.fromkeys(failed))
    if backups:
        ctx.versions["ai_backup_model"] = "; ".join(dict.fromkeys(backups))


async def finish(ctx: TurnContext) -> AgentReply:
    started = time.perf_counter()
    step, session = ctx.step, ctx.session
    assert step is not None, "a turn must end with a decision"
    locale = locale_of(ctx)
    text = await compose(ctx, locale)
    if text:
        session.history.append(Message(role="agent", text=text, at=ctx.now, trace_id=ctx.trace_id))
    session.awaiting = step.awaiting
    session.turn_index += 1
    session.updated_at = ctx.now
    await _trim(ctx)
    ctx.steps.append(
        TraceStep(
            stage="finish", status="ok", duration_ms=(time.perf_counter() - started) * 1000, detail=step.decision.value
        )
    )

    note_ai_events(ctx, ctx.ai_events)
    citations = tuple(dict.fromkeys(c for s in (*ctx.earlier, step) for c in s.citations))
    fields = understanding_fields(ctx.understanding)
    fields["versions"] = {**base_versions(ctx.tenant), **fields.get("versions", {}), **ctx.versions}
    calls = tuple(call.model_copy(update={"arguments": redact_mapping(call.arguments)}) for call in ctx.tool_calls)
    trace = DecisionTrace(
        trace_id=ctx.trace_id,
        request_id=ctx.request_id,
        tenant_id=ctx.tenant.tenant_id,
        conversation_id=session.conversation_id,
        turn_index=session.turn_index - 1,
        customer_message=redact(ctx.text),
        **fields,
        active_intent=session.active_intent,
        identity=session.identity.model_copy(),
        risk_categories=tuple(session.risk_categories),
        evidence=tuple(ctx.evidence),
        evidence_empty_reason=ctx.evidence_empty_reason,
        knowledge_answer=any(s.knowledge for s in (*ctx.earlier, step)),
        decision=step.decision,
        decision_reason=redact(step.reason),
        response_text=redact(text),  # the customer gets `text`; the stored record hides personal values
        response_citations=citations,
        escalation_reason=step.escalation if step.decision is Decision.HANDOFF else None,
        escalation_kind=step.escalation_kind if step.decision is Decision.HANDOFF else None,
        handoff_case_id=(ctx.handoff_case_id or session.handoff_case_id) if step.decision is Decision.HANDOFF else None,
        tool_calls=calls,
        policy=tuple(ctx.policy),
        proposals=tuple(
            ProposalRecord(proposal_id=a.proposal_id, tool=a.tool, state=a.state.value)
            for a in session.actions
            if a.proposal_id in ctx.proposal_ids
        ),
        errors=tuple(redact(e) for e in ctx.errors),
        agent_mode=ctx.agent_mode,
        agent_plan=redacted_plan(session.agent_plan),
        agent_steps=tuple(ctx.agent_steps),
        fallback_reason=redact(ctx.fallback_reason) if ctx.fallback_reason else None,
        shadow_plan=ctx.shadow_plan,
        shadow_move=ctx.shadow_move,
        shadow_error=ctx.shadow_error,
        steps=tuple(ctx.steps),
        latency_ms=(time.perf_counter() - ctx.started) * 1000,
    )
    problems = record_problems(trace)
    if problems:  # a bug in the core, never the customer's doing: fail loudly rather than store a thin record
        raise ValueError(f"incomplete trace {trace.trace_id}: {'; '.join(problems)}")
    await ctx.deps.sessions.save(session)
    await ctx.deps.traces.add(trace)
    log_turn_events(ctx, trace)
    return AgentReply(
        request_id=ctx.request_id,
        tenant_id=ctx.tenant.tenant_id,
        conversation_id=session.conversation_id,
        text=text,
        locale=locale,
        decision=step.decision,
        citations=citations,
        policy_quotes=policy_quotes(ctx),
        trace_id=ctx.trace_id,
        handoff_case_id=trace.handoff_case_id,
        awaiting=step.awaiting,
    )


async def _load(
    deps: Deps, tenant: TenantConfig, conversation_id: str, text: str, request_id: str | None, channel: str
) -> TurnContext:
    started = time.perf_counter()
    now = deps.clock.now()
    session = await deps.sessions.load(tenant.tenant_id, conversation_id) or _new_session(
        tenant, conversation_id, now, channel
    )
    ctx = TurnContext(
        deps=deps,
        tenant=tenant,
        session=session,
        text=text,
        now=now,
        request_id=request_id or uuid.uuid4().hex,
        trace_id=uuid.uuid4().hex,
    )
    session.history.append(Message(role="customer", text=text, at=now, trace_id=ctx.trace_id))
    created = "created" if session.turn_index == 0 and len(session.history) == 1 else "loaded"
    ctx.steps.append(
        TraceStep(
            stage="load", status="ok", duration_ms=(time.perf_counter() - started) * 1000, detail=f"session {created}"
        )
    )
    return ctx


def _new_session(tenant: TenantConfig, conversation_id: str, now: datetime, channel: str) -> SessionState:
    return SessionState(
        tenant_id=tenant.tenant_id,
        conversation_id=conversation_id,
        channel=channel,
        language=Language(tenant.default_locale.value),
        created_at=now,
        updated_at=now,
    )


async def run_turn(
    deps: Deps,
    tenant: TenantConfig,
    conversation_id: str,
    text: str,
    *,
    request_id: str | None = None,
    channel: str = "web",
) -> AgentReply:
    """Handle one customer message start to finish, one message at a time per conversation."""
    async with deps.sessions.lock(tenant.tenant_id, conversation_id):
        ctx = await _load(deps, tenant, conversation_id, text, request_id, channel)
        with turn_context(
            tenant_id=tenant.tenant_id,
            conversation_id=conversation_id,
            request_id=ctx.request_id,
            trace_id=ctx.trace_id,
        ):
            log.info("turn_start", turn_index=ctx.session.turn_index, channel=channel, message_chars=len(text))
            with ai_events() as events:
                ctx.ai_events = events
                flow = agent_flow(ctx)
                if flow == "agent":
                    for stage in FRONT_STAGES:
                        await run_stage(ctx, stage)
                    resume_plan_after_confirmation(ctx)
                    await run_stage(ctx, AGENT_STAGE)
                    if ctx.fallback_reason is not None and ctx.step is None:  # the loop gave up: the usual middle
                        for stage in MIDDLE_STAGES:
                            await run_stage(ctx, stage)
                    await run_stage(ctx, HANDOFF_STAGE)
                else:
                    for stage in SHADOW_STAGES if flow == "shadow" else STAGES:
                        await run_stage(ctx, stage)
                return await finish(ctx)
