"""What the agent loop does with the read moves, and what it shows the planner: the checks are all code.

LookUp(tool, arguments) is worked like this, and the first failing check refuses the move (the picker is told why):
  the tool is published, allowed by the permission gate (gates.check_tool) and only READS (a write is refused here: a
  write is an action, and an action goes through the whole gate order of actions.py); the arguments fit the tool's
  schema; every order id came from the customer's own messages or an earlier shop answer of this conversation (never
  from the model alone); a customer_id argument is the verified customer's. Then, when the tool touches personal
data and
  the customer is not verified yet, the move BECOMES the identity step (identity.ensure_verified asks for the order
  number and phone, exactly as today): nothing is read before that. The read itself is shopcalls.call_read (one retry in
  the turn); an order that is not the customer's is an immediate ownership handoff with no data, an order the shop does
  not know is asked about once (lookup._not_found), and facts of the order are kept on the session only for the
  customer's own order.

SearchPolicy(query) runs knowledge.quote_for; the passages (id and a short text) go back to the picker.

Results go back to the picker as short redacted summaries: only the fields it needs (never an address, a phone, a name).
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from agent_service.actions import identity, lookup, permissions, shop_calls
from agent_service.contracts.json_schema import validate
from agent_service.contracts.tools import ToolSpec
from agent_service.domain.agent import (
    ActionMenuEntry,
    AgentView,
    CheckRecord,
    FindTools,
    FocusDomain,
    LookUp,
    OrderBrief,
    PassageBrief,
    SearchPolicy,
    ToolMenuEntry,
)
from agent_service.domain.decision import Decision, EscalationReason
from agent_service.domain.session import SessionState
from agent_service.handoff.redaction import redact, redact_mapping
from agent_service.knowledge import answers
from agent_service.knowledge.agent import NotFound
from agent_service.observability import get_logger
from agent_service.turn.context import PlannedIntent, Step, TurnContext, locale_of
from agent_service.understanding.rules import extract_order_ids
from agent_service.understanding.text import normalize

log = get_logger(__name__)
HISTORY_MESSAGES = 6
MAX_RESULT_CHARS = 1200
PASSAGE_CHARS = 280
MAX_ORDERS_SHOWN = 10
MAX_SEEN_IDS = 30
MAX_PASSAGES_SHOWN = 3
SHORTLIST_OVER = 10  # the tool menu is cut down to the reader's intents when there are more tools than this
# The ranked shortlist's weights, highest first; the tool's name breaks ties.
RANK_INTENT = 100
RANK_OVERLAP = 15
RANK_DOMAIN = 8
RANK_READ = 5
RANK_VERIFY = 2
TOOL_SEARCH_LIMIT = 12  # the most tools one find_tools result lists
MAX_SEARCH_DESCRIPTION = 120  # a found tool's description is capped so a full result fits the planner's view
MAX_SEARCH_RESULT = 1200  # the same budget as planner.MAX_RESULT_SHOWN (a test keeps them together)
SEARCH_NAME = 15  # find_tools weights: a query token in the name, title, description, capability or domain
SEARCH_TITLE = 8
SEARCH_DESCRIPTION = 2
SEARCH_LABEL = 5  # a token in the capability or the domain counts once
SEARCH_EXACT = 100  # the whole name, or its beginning, is the query
SEARCH_PREFIX = 60
ORDER_FIELDS = ("order_id", "order_status", "placed_at", "delivered_at", "expected_delivery_date", "order_total")


@dataclass
class ReadResult:
    """What a read move came to: a redacted summary, a step that ends the turn (if any), and the checks it made."""

    result: str
    step: Step | None = None
    checks: list[CheckRecord] = field(default_factory=list)

    @property
    def refused(self) -> bool:
        return any(not c.passed for c in self.checks)


def _check(name: str, passed: bool, reason: str = "") -> CheckRecord:
    return CheckRecord(name=name, passed=passed, reason="" if passed else reason)


def _handoff(reason: EscalationReason, why: str) -> Step:
    return Step(Decision.HANDOFF, reason=why, reply_key=f"handoff_{reason.value}", escalation=reason, awaiting="human")


# ---- where an order id may come from ----


def remember_order_ids(session: SessionState, ids: list[str]) -> None:
    """Keep the order numbers the customer wrote or the shop returned, so a later move may use them."""
    for order_id in ids:
        if order_id and order_id not in session.order_ids_seen:
            session.order_ids_seen.append(order_id)
    del session.order_ids_seen[:-MAX_SEEN_IDS]


def known_order_ids(ctx: TurnContext) -> set[str]:
    """Every order number this conversation really contains: the customer's messages (this one and the recent ones),
    the details collected, what was offered as a choice, and what the shop returned. Case does not matter."""
    session = ctx.session
    found: set[str] = set(session.order_ids_seen) | set(session.order_choices)
    found |= {str(value) for key, value in session.slots.items() if key == "order_id"}
    found |= {str(session.facts["order_id"])} if session.facts.get("order_id") else set()
    found |= {o["order_id"] for o in ctx.agent_listing if "order_id" in o}
    texts = [ctx.text, *(m.text for m in session.history if m.role == "customer")]
    for text in texts:
        found |= {order_id for _, _, order_id in extract_order_ids(normalize(text), ctx.tenant)}
    return {order_id.upper() for order_id in found}


# ---- the read moves ----


def _order_summary(data: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    brief: dict[str, Any] = {k: data[k] for k in ORDER_FIELDS if k in data}
    if "days_late" in facts:
        brief["days_late"] = facts["days_late"]
    if isinstance(data.get("returns"), list):  # a return and refund lookup: the model sees where each one is
        keys = ("return_id", "status", "qc_result", "refund_amount_egp", "refund_destination")
        brief["returns"] = [
            {k: r[k] for k in keys if r.get(k) is not None} for r in data["returns"][:3] if isinstance(r, dict)
        ]
    return brief


def _planned_for(ctx: TurnContext, tool: ToolSpec) -> PlannedIntent:
    """The intent the identity questions are asked for: the one that reads with this tool, else any lookup intent."""
    for name, spec in ctx.tenant.intents.items():
        if spec.kind == "lookup" and spec.lookup_tool == tool.name:
            return PlannedIntent(name, "lookup")
    name = next(n for n, s in ctx.tenant.intents.items() if s.kind == "lookup")
    return PlannedIntent(name, "lookup")


async def look_up(ctx: TurnContext, move: LookUp) -> ReadResult:
    from agent_service.turn.stages import _tools  # imported here: stages imports the agent module through the pipeline

    session = ctx.session
    tools = await _tools(ctx)
    if tools is None:
        step = _handoff(EscalationReason.DEPENDENCY_UNAVAILABLE, "the shop's tool list is not available")
        return ReadResult("the shop's tool list is not available", step)
    tool = tools.get(move.tool)
    checks = [_check("tool_is_published", tool is not None, f"{move.tool!r} is not a tool this shop publishes")]
    if tool is None:
        return ReadResult("refused", None, checks)
    gate = permissions.check_tool(ctx.tenant, tool)
    checks.append(_check("tool_is_allowed", gate.allowed, gate.detail))
    checks.append(
        _check("tool_only_reads", tool.operation_kind == "read", f"{tool.name} changes something: that is an action")
    )
    problems = validate(tool.input_schema, move.arguments)
    checks.append(_check("arguments_match_the_schema", not problems, "; ".join(problems)))
    known = known_order_ids(ctx)
    invented = [str(v) for k, v in move.arguments.items() if k.endswith("order_id") and str(v).upper() not in known]
    checks.append(
        _check(
            "order_id_is_known",
            not invented,
            f"order number {', '.join(invented)} is not one the customer or the shop gave",
        )
    )
    customer = move.arguments.get("customer_id")
    own = customer is None or (session.identity.verified and customer == session.identity.customer_id)
    checks.append(
        _check("customer_id_is_the_verified_customer", own, "a customer id other than the verified customer's")
    )
    if any(not c.passed for c in checks):
        return ReadResult("refused", None, checks)

    if tool.name == ctx.tenant.identity.verify_tool or (tool.requires_identity and not session.identity.verified):
        ctx.plan = ctx.plan or _planned_for(ctx, tool)
        if (first := await identity.ensure_verified(ctx)) is not None:
            return ReadResult(f"identity first: {first.decision.value}", first, checks)  # nothing is read before this
        if tool.name == ctx.tenant.identity.verify_tool:
            return ReadResult("the customer is verified", None, checks)

    outcome = await shop_calls.call_read(ctx, tool.name, dict(move.arguments))
    asked = move.arguments.get("order_id")
    if not outcome.ok:
        if outcome.error_code == "OWNERSHIP_DENIED" and asked is not None:
            step = lookup._not_theirs(ctx, "the order belongs to another customer")
            return ReadResult("that order is not the customer's", step, checks)
        if outcome.error_code == "NOT_FOUND" and asked is not None:
            step = await lookup._not_found(ctx, str(asked))
            return ReadResult("the shop does not know that order number", step, checks)
        return ReadResult(
            "the read failed", shop_calls.failed_read(ctx, f"reading {tool.name} ({outcome.error_code})"), checks
        )
    data = outcome.data
    if not shop_calls.output_complete(tool, data):
        return ReadResult(
            "the read failed", shop_calls.failed_read(ctx, f"reading {tool.name} (incomplete answer)"), checks
        )
    session.tool_failures = 0
    if "order_id" in data and "customer_id" in data:
        return _order_result(ctx, data, asked, checks)
    if isinstance(data.get("orders"), list):
        return _listing_result(ctx, data["orders"], checks)
    text = json.dumps(redact_mapping(data), ensure_ascii=False, default=str)
    return ReadResult(text[:MAX_RESULT_CHARS], None, checks)


def _order_result(ctx: TurnContext, data: dict[str, Any], asked: Any, checks: list[CheckRecord]) -> ReadResult:
    session = ctx.session
    if asked is not None and data.get("order_id") != asked:  # the shop answered about another order: not trusted
        step = shop_calls.failed_read(ctx, "reading the order (the answer was for a different order)")
        return ReadResult("the read failed", step, checks)
    if data.get("customer_id") != session.identity.customer_id:
        step = lookup._not_theirs(ctx, "the order belongs to another customer")
        return ReadResult("that order is not the customer's", step, checks)  # not a word of the order's data
    session.order_misses = 0
    session.facts = lookup.derive_order_facts(data, ctx.deps.clock.today())
    remember_order_ids(session, [str(data["order_id"])])
    summary = _order_summary(data, session.facts)
    return ReadResult(json.dumps(summary, ensure_ascii=False, default=str), None, checks)


def _listing_result(ctx: TurnContext, orders: list[Any], checks: list[CheckRecord]) -> ReadResult:
    mine = [o for o in orders if isinstance(o, dict) and o.get("order_id")]
    mine.sort(key=lambda o: str(o.get("placed_at", "")), reverse=True)
    ctx.agent_listing = [{k: str(v) for k, v in o.items() if k in ("order_id", "placed_at")} for o in mine]
    remember_order_ids(ctx.session, [str(o["order_id"]) for o in mine])
    shown = [
        {k: o[k] for k in ("order_id", "order_status", "placed_at", "order_total") if k in o}
        for o in mine[:MAX_ORDERS_SHOWN]
    ]
    return ReadResult(json.dumps({"orders": shown}, ensure_ascii=False, default=str), None, checks)


async def _research(ctx: TurnContext, move: SearchPolicy) -> ReadResult:
    """SearchPolicy with the knowledge agent: search, search again if needed, then answer or say what is missing."""
    try:
        outcome = await answers.research(ctx, ctx.text, None, query=move.query)
    except answers.SearchUnavailable:
        step = _handoff(EscalationReason.DEPENDENCY_UNAVAILABLE, "the policy search is unavailable")
        return ReadResult("the policy search is unavailable", step)
    if isinstance(outcome, NotFound):
        ctx.session.no_evidence_count += 1
        return ReadResult(f"no policy passage answers this: {outcome.what_was_missing}")
    ctx.session.no_evidence_count = 0
    passages = outcome.passages[:MAX_PASSAGES_SHOWN]
    answers.record_evidence(ctx, passages)
    known = {p.passage_id for p in ctx.agent_passages}
    ctx.agent_passages.extend(p for p in passages if p.passage_id not in known)
    if outcome.text:  # the agent's own words, already checked against the passages
        ctx.agent_policy_text, ctx.agent_policy_citations = outcome.text, outcome.citations
    shown = [{"id": p.citation, "text": redact(p.text)[:PASSAGE_CHARS]} for p in passages]
    return ReadResult(json.dumps(shown, ensure_ascii=False))


async def search_policy(ctx: TurnContext, move: SearchPolicy) -> ReadResult:
    if ctx.deps.knowledge_agent is not None:
        return await _research(ctx, move)
    errors_before = len(ctx.errors)
    passages = await answers.quote_for(ctx, move.query)
    if not passages and any(e.startswith("policy search failed") for e in ctx.errors[errors_before:]):
        step = _handoff(EscalationReason.DEPENDENCY_UNAVAILABLE, "the policy search is unavailable")
        return ReadResult("the policy search is unavailable", step)
    if not passages:
        ctx.session.no_evidence_count += 1
        return ReadResult("no policy passage answers this")
    ctx.session.no_evidence_count = 0
    known = {p.passage_id for p in ctx.agent_passages}
    ctx.agent_passages.extend(p for p in passages if p.passage_id not in known)
    shown = [{"id": p.citation, "text": redact(p.text)[:PASSAGE_CHARS]} for p in passages]
    return ReadResult(json.dumps(shown, ensure_ascii=False))


# ---- what the picker is shown ----


def _shortlist(tools: dict[str, ToolSpec], ctx: TurnContext) -> list[ToolSpec]:
    """All the allowed tools, or the ones the reader's intents point at when there are many."""
    allowed = [t for t in tools.values() if permissions.check_tool(ctx.tenant, t).allowed]
    if len(allowed) <= SHORTLIST_OVER:
        return allowed
    if not ctx.deps.tool_search:
        return _old_shortlist(allowed, ctx)
    return _ranked_shortlist(allowed, ctx)


def _old_shortlist(allowed: list[ToolSpec], ctx: TurnContext) -> list[ToolSpec]:
    """Today's menu, unchanged: every read plus the reader's intent tools (the compatibility contract)."""
    wanted = {ctx.tenant.identity.verify_tool}
    for intent in ctx.understanding.intents if ctx.understanding else ():
        spec = ctx.tenant.intents.get(intent.name)
        if spec is not None:
            wanted |= {t for t in (spec.lookup_tool, spec.action_tool) if t}
    wanted |= {t.name for t in allowed if t.operation_kind == "read"}  # reads are cheap to show
    return [t for t in allowed if t.name in wanted]


def _words(*texts: str) -> set[str]:
    """The lowercased word tokens of the given texts, one letter words dropped as noise."""
    return {word for text in texts for word in re.findall(r"\w+", normalize(text)) if len(word) > 1}


def _score(tool: ToolSpec, wanted: set[str], verify: str, words: set[str], texts: list[str]) -> int:
    """How well a tool matches this turn: intent membership, word overlap, domain, read, verification."""
    score = RANK_INTENT if tool.name in wanted else 0
    score += RANK_OVERLAP * len(_words(tool.name, tool.title, tool.description, tool.capability) & words)
    domain = normalize(tool.domain)
    if domain and any(domain in text for text in texts):
        score += RANK_DOMAIN
    if tool.operation_kind == "read":
        score += RANK_READ
    if tool.name == verify:
        score += RANK_VERIFY
    return score


def _ranked_shortlist(allowed: list[ToolSpec], ctx: TurnContext) -> list[ToolSpec]:
    """The flag-on menu: intent and verification tools always, then the best matches, capped at SHORTLIST_OVER.

    Unlike the old menu it also scores reads, so a read can fall outside the cap and be found through find_tools
    (phase 7). The flag is the consent to trade an unbounded menu for a bounded one plus search.
    """
    intent_names = [i.name for i in ctx.understanding.intents] if ctx.understanding else []
    verify = ctx.tenant.identity.verify_tool
    wanted = {verify}
    for name in intent_names:
        spec = ctx.tenant.intents.get(name)
        if spec is not None:
            wanted |= {t for t in (spec.lookup_tool, spec.action_tool) if t}
    words = _words(ctx.text, *intent_names)
    texts = [normalize(ctx.text), *(normalize(name) for name in intent_names)]
    scores = {t.name: _score(t, wanted, verify, words, texts) for t in allowed}
    ranked = sorted(allowed, key=lambda t: (-scores[t.name], t.name))

    kept = {t.name: t for t in ranked if t.name in wanted}
    if len(kept) > SHORTLIST_OVER:  # the cap is soft: an intent tool must stay reachable through its intent
        log.warning("shortlist_intent_overflow", tenant_id=ctx.tenant.tenant_id, tools=len(kept))
        return [t for t in ranked if t.name in kept]
    for t in ranked:
        if len(kept) >= SHORTLIST_OVER:
            break
        if t.name not in kept and scores[t.name] > 0:
            kept[t.name] = t
    if len(kept) < SHORTLIST_OVER:  # never an artificially short menu: fill with reads, by name
        for t in sorted(allowed, key=lambda t: t.name):
            if len(kept) >= SHORTLIST_OVER:
                break
            if t.operation_kind == "read" and t.name not in kept:
                kept[t.name] = t
    return [t for t in ranked if t.name in kept]


def domains_of(tools: dict[str, ToolSpec]) -> tuple[str, ...]:
    """Every published domain, sorted; a tool without one is in "general" (a blank domain is never invisible)."""
    return tuple(sorted({t.domain or "general" for t in tools.values()}))


def _rank_tools(tools: list[ToolSpec], query: str) -> list[ToolSpec]:
    """The find_tools order: a deterministic match of the query's words against each tool's labels.

    No model call and no stemming. The whole name (or its beginning) wins; then each query word found in the name,
    title, description, capability or domain adds its field's weight. The name breaks a tie.
    """
    words = _words(query)
    needle = normalize(query).strip()
    if not words and not needle:
        return sorted(tools, key=lambda t: t.name)

    def score(tool: ToolSpec) -> int:
        name = normalize(tool.name)
        score = 0
        if needle and name == needle:
            score += SEARCH_EXACT
        elif needle and name.startswith(needle):
            score += SEARCH_PREFIX
        score += SEARCH_NAME * len(_words(tool.name) & words)
        score += SEARCH_TITLE * len(_words(tool.title) & words)
        score += SEARCH_DESCRIPTION * len(_words(tool.description) & words)
        score += SEARCH_LABEL * len((_words(tool.capability) | _words(tool.domain)) & words)
        return score

    return sorted(tools, key=lambda t: (-score(t), t.name))


async def find_tools(ctx: TurnContext, move: FindTools) -> ReadResult:
    """List the published tools whose labels match the query; metadata only, never a tool call or customer data."""
    from agent_service.turn.stages import _tools  # imported here: stages imports the agent module through the pipeline

    tools = await _tools(ctx)
    if tools is None:
        return ReadResult("the shop's tool list is not available")
    allowed = [t for t in tools.values() if permissions.check_tool(ctx.tenant, t).allowed]
    ranked = _rank_tools(allowed, move.query)
    shown = [
        {
            "name": t.name,
            "title": t.title,
            "description": (t.description or "")[:MAX_SEARCH_DESCRIPTION],
            "kind": "read" if t.operation_kind == "read" else "write",
            "domain": t.domain or "general",
            "arguments": t.input_schema,
        }
        for t in ranked[:TOOL_SEARCH_LIMIT]
    ]
    # Keep the whole result inside the planner's view: a cut JSON is worse than an honest "truncated".
    while len(shown) > 1 and len(_search_result(shown, len(ranked))) > MAX_SEARCH_RESULT:
        shown.pop()
    return ReadResult(_search_result(shown, len(ranked)))


def _search_result(shown: list[dict[str, Any]], total: int) -> str:
    return json.dumps(
        {"tools": shown, "total": total, "truncated": total > len(shown)}, ensure_ascii=False, default=str
    )


async def focus_domain(ctx: TurnContext, move: FocusDomain) -> ReadResult:
    """Narrow this turn's menu to one domain and list its tools by name and title (no arguments, no descriptions)."""
    from agent_service.turn.stages import _tools  # imported here: stages imports the agent module through the pipeline

    tools = await _tools(ctx)
    if tools is None:
        return ReadResult("the shop's tool list is not available")
    allowed = [t for t in tools.values() if permissions.check_tool(ctx.tenant, t).allowed]
    in_domain = [t for t in allowed if (t.domain or "general") == move.domain]
    if not in_domain:
        available = ", ".join(domains_of({t.name: t for t in allowed})) or "none"
        return ReadResult(
            "refused",
            None,
            [_check("domain_has_tools", False, f"{move.domain!r} has no allowed tool (available: {available})")],
        )
    ctx.focus_domain = move.domain
    listing = [{"name": t.name, "title": t.title} for t in sorted(in_domain, key=lambda t: t.name)]
    return ReadResult(json.dumps({"domain": move.domain, "tools": listing}, ensure_ascii=False, default=str))


async def build_view(ctx: TurnContext, refused: str | None, moves: list[Any]) -> AgentView:
    """Everything the planner may see this ask, built by code with personal values hidden."""
    from agent_service.turn.stages import _tools  # imported here: stages imports the agent module through the pipeline

    session, reading = ctx.session, ctx.understanding
    tools = await _tools(ctx) or {}
    shortlist = _shortlist(tools, ctx)
    if ctx.focus_domain:  # a view filter only: look_up still checks publication, permission and identity
        shortlist = [t for t in shortlist if (t.domain or "general") == ctx.focus_domain]
    menu = [
        ToolMenuEntry(
            name=t.name,
            description=t.description or t.title,
            kind="read" if t.operation_kind == "read" else "write",
            domain=t.domain or "general",
            arguments=t.input_schema,
        )
        for t in shortlist
    ]
    actions = [
        ActionMenuEntry(intent=name, description=spec.description)
        for name, spec in ctx.tenant.intents.items()
        if spec.kind == "action"
    ]
    orders: list[OrderBrief] = []
    if session.identity.verified and session.facts.get("order_id"):
        facts = session.facts
        orders.append(
            OrderBrief(
                order_id=str(facts["order_id"]),
                status=str(facts.get("order_status", "")),
                delivered_at=str(facts["delivered_at"])[:10] if facts.get("delivered_at") else None,
                expected_delivery_date=str(facts["expected_delivery_date"])[:10]
                if facts.get("expected_delivery_date")
                else None,
                total=float(facts["order_total"]) if isinstance(facts.get("order_total"), int | float) else None,
                days_late=int(facts["days_late"]) if isinstance(facts.get("days_late"), int) else None,
            )
        )
    recent = session.history[-(HISTORY_MESSAGES + 1) : -1]  # the current message is shown on its own
    return AgentView(
        message=redact(ctx.text),
        turn_id=ctx.trace_id,
        locale=locale_of(ctx).value,
        history=[f"{m.role}: {redact(m.text)}" for m in recent],
        language=reading.language.value if reading else None,
        intents=[i.name for i in reading.intents] if reading else [],
        entities={k: str(v) for k, v in redact_mapping(reading.entities).items()} if reading else {},
        frustration=reading.frustration if reading else "low",
        identity_verified=session.identity.verified,
        customer_id=session.identity.customer_id if session.identity.verified else None,
        orders=orders,
        known_order_ids=sorted(known_order_ids(ctx)),
        passages=[PassageBrief(id=p.citation, text=redact(p.text)[:PASSAGE_CHARS]) for p in ctx.agent_passages],
        no_evidence_count=session.no_evidence_count,
        questions_asked=session.agent_questions,
        frustration_strikes=session.frustration_strikes,
        tools=menu,
        tool_search=ctx.deps.tool_search,
        domains=domains_of(tools) if ctx.deps.tool_search else (),
        actions=actions,
        plan=session.agent_plan,
        moves=list(moves),
        refused=refused,
        pending=session.agent_pending,
        active_request=session.active_intent,
        requests_so_far=list(session.intents_seen),
        details_given={k: (redact(v) if k == "order_id" else "given") for k, v in session.slots.items() if v},
        told_already=[
            f"{s.decision.value}: {s.reply_key} {s.values.get('reference', '')}".strip() for s in ctx.earlier
        ],
    )
