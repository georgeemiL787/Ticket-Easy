"""The agent's tool menu: the old shortlist when the flag is off, and the ranked one when it is on.

Phase 6 carries a publication's domain onto the ToolSpec and the menu, and ranks the menu deterministically behind
AGENT_TOOL_SEARCH. Phase 7 adds the find-tools move and the per-turn domain focus behind the same flag; the flag is
never turned on by default.
"""

import json
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from agent_service.actions.tool_registry import CapabilityRegistry
from agent_service.agent.loop import check_move
from agent_service.agent.planner import MAX_RESULT_SHOWN
from agent_service.agent.reads import (
    MAX_SEARCH_RESULT,
    SHORTLIST_OVER,
    TOOL_SEARCH_LIMIT,
    _rank_tools,
    _shortlist,
    build_view,
    domains_of,
    find_tools,
    focus_domain,
    look_up,
)
from agent_service.container import Container
from agent_service.contracts.tools import ToolResult, ToolSpec
from agent_service.domain.agent import AgentStepRecord, FindTools, FocusDomain, LookUp, Reply, ReplyPlan, parse_move
from agent_service.domain.decision import Decision
from agent_service.domain.session import SessionState
from agent_service.domain.tenant import IntentSpec, TenantRegistry
from agent_service.turn.context import TurnContext
from agent_service.turn.handler import Orchestrator
from tests.fakes import FunctionPlanner

T = "shop_001"
NOW = datetime(2026, 9, 28, 12, 0)


def tool(
    name: str,
    *,
    kind: str = "read",
    domain: str = "",
    description: str = "",
    title: str = "",
    input_schema: dict[str, Any] | None = None,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        capability=name,
        title=title,
        description=description,
        operation_kind=kind,
        domain=domain,
        input_schema=input_schema or {},
    )


def ranked_ctx(
    c: Container,
    *,
    tool_search: bool,
    text: str = "where is my order",
    intents: tuple[str, ...] = ("order_status",),
) -> Any:
    tenant = c.tenants.get(T)
    permissions = tenant.permissions.model_copy(update={"allowed_tools": ["*"]})
    tenant = tenant.model_copy(update={"permissions": permissions})
    return SimpleNamespace(
        tenant=tenant,
        deps=SimpleNamespace(tool_search=tool_search),
        text=text,
        understanding=SimpleNamespace(intents=[SimpleNamespace(name=i) for i in intents]),
    )


def twelve_tools() -> dict[str, ToolSpec]:
    ordered = [
        tool("verify_customer"),
        tool("get_order"),
        tool("list_customer_orders"),
        tool("create_return", kind="create"),
        tool("cancel_order", kind="update"),
        *(tool(f"z_read_{letter}") for letter in "abcdefg"),
    ]
    return {t.name: t for t in ordered}


# ---- the flag off: today's menu, exactly ----


def test_shortlist_is_unchanged_when_the_flag_is_off(c: Container) -> None:
    tools = twelve_tools()
    names = [t.name for t in _shortlist(tools, ranked_ctx(c, tool_search=False))]
    assert names == [
        "verify_customer",
        "get_order",
        "list_customer_orders",
        *(f"z_read_{letter}" for letter in "abcdefg"),
    ]


def test_the_flag_off_does_not_change_a_small_menu(c: Container) -> None:
    tools = {t.name: t for t in [tool("verify_customer"), tool("get_order"), tool("create_refund", kind="create")]}
    assert [t.name for t in _shortlist(tools, ranked_ctx(c, tool_search=False))] == [
        "verify_customer",
        "get_order",
        "create_refund",
    ]


# ---- the flag on: bounded, deterministic, intent tools kept ----


def test_ranked_shortlist_keeps_intent_tools(c: Container) -> None:
    names = {t.name for t in _shortlist(twelve_tools(), ranked_ctx(c, tool_search=True))}
    assert {"verify_customer", "get_order"} <= names


def test_ranked_shortlist_caps_the_menu_at_ten(c: Container) -> None:
    assert len(_shortlist(twelve_tools(), ranked_ctx(c, tool_search=True))) == SHORTLIST_OVER


def test_ranked_shortlist_is_deterministic(c: Container) -> None:
    ctx = ranked_ctx(c, tool_search=True)
    assert [t.name for t in _shortlist(twelve_tools(), ctx)] == [t.name for t in _shortlist(twelve_tools(), ctx)]


def test_ranked_shortlist_prefers_a_domain_matched_read(c: Container) -> None:
    ordered = [tool("verify_customer"), tool("get_order")]
    ordered += [tool(f"a_read_{n}") for n in range(1, 10)]
    ordered.append(tool("zzz_refunds", domain="refunds"))
    tools = {t.name: t for t in ordered}
    names = {t.name for t in _shortlist(tools, ranked_ctx(c, tool_search=True, text="I want a refunds update"))}
    assert "zzz_refunds" in names and "a_read_8" not in names  # the match beats the name order for the last place


def test_ranked_shortlist_intent_overflow_is_the_only_overflow(c: Container) -> None:
    intents = {f"look_{n}": IntentSpec(kind="lookup", lookup_tool=f"t_{n}") for n in range(1, 12)}
    tenant = c.tenants.get(T)
    tenant = tenant.model_copy(update={"permissions": tenant.permissions.model_copy(update={"allowed_tools": ["*"]})})
    tenant = tenant.model_copy(update={"intents": intents})
    ctx = SimpleNamespace(
        tenant=tenant,
        deps=SimpleNamespace(tool_search=True),
        text="where is my order",
        understanding=SimpleNamespace(intents=[SimpleNamespace(name=name) for name in intents]),
    )
    tools = {t.name: t for t in [tool("verify_customer"), *(tool(f"t_{n}") for n in range(1, 12))]}
    names = [t.name for t in _shortlist(tools, ctx)]
    assert len(names) == 12 > SHORTLIST_OVER  # dropping an intent tool would make its action unreachable
    assert set(names) == set(tools)


def test_ranked_shortlist_never_includes_a_disallowed_tool(c: Container) -> None:
    tools = twelve_tools()
    refused = tool("delete_customer")
    refused = refused.model_copy(update={"human_only": True})
    tools["delete_customer"] = refused
    ctx = ranked_ctx(c, tool_search=True)
    assert "delete_customer" not in {t.name for t in _shortlist(tools, ctx)}


# ---- domains on the menu ----


def test_domains_of_is_sorted_and_never_blank() -> None:
    tools = {
        "a": tool("a", domain="orders"),
        "b": tool("b"),
        "c": tool("c", domain="customers"),
        "d": tool("d", domain="orders"),
    }
    assert domains_of(tools) == ("customers", "general", "orders")


def orch(c: Container, **options: Any) -> Orchestrator:
    base: dict[str, Any] = {"tenants": c.tenants, "capabilities": c.capabilities}
    return Orchestrator(
        clock=c.clock, sessions=c.sessions, traces=c.traces, cases=c.cases, **{**base, **options}
    )  # fmt: skip


def context(
    c: Container,
    deps: Any,
    *,
    tenant: Any = None,
    text: str = "where is my order",
    conversation: str = "conv-search",
) -> TurnContext:
    session = SessionState(tenant_id=T, conversation_id=conversation, created_at=NOW, updated_at=NOW)
    return TurnContext(
        deps=deps,
        tenant=tenant or c.tenants.get(T),
        session=session,
        text=text,
        now=NOW,
        request_id="r",
        trace_id="t",
    )


async def test_the_menu_shows_a_domain_and_the_summary_only_when_the_flag_is_on(c: Container) -> None:
    o = orch(c)
    off = await build_view(context(c, o._deps), None, [])
    assert off.tool_search is False and off.domains == ()
    assert off.tools and all(entry.domain == "general" for entry in off.tools)  # the simulated tools carry no domain

    on = await build_view(context(c, replace(o._deps, tool_search=True)), None, [])
    assert on.tool_search is True and on.domains == ("general",)
    assert on.tools and all(entry.domain == "general" for entry in on.tools)


# ---- the find-tools move and the per-turn domain focus (phase 7) ----


class FakeCapabilities:
    """A shop with a fixed tool list and one canned read answer, counting the calls it receives."""

    def __init__(self, tools: list[ToolSpec], data: dict[str, Any] | None = None) -> None:
        self._tools = list(tools)
        self.data = {"answer": "the refund window is 14 days"} if data is None else data
        self.calls: list[Any] = []

    async def list_tools(self, tenant_id: str) -> list[ToolSpec]:
        return list(self._tools)

    async def call_tool(self, tenant_id: str, request: Any) -> ToolResult:
        self.calls.append(request)
        return ToolResult(status="success", data=dict(self.data))


def allowed_tenant(c: Container) -> Any:
    tenant = c.tenants.get(T)
    return tenant.model_copy(update={"permissions": tenant.permissions.model_copy(update={"allowed_tools": ("*",)})})


def search_fixture() -> list[ToolSpec]:
    """Twelve reads: the ranked menu keeps ten, so the refunds read is reachable only through find_tools."""
    hidden = tool(
        "z_read_refund", title="Refund status", description="refund status for an order", domain="refunds"
    )
    hidden = hidden.model_copy(update={"requires_identity": False, "exposes_personal_data": False})
    return [
        tool("verify_customer"),
        *(tool(f"a_read_{n:02d}") for n in range(1, 10)),
        hidden,
        tool("z_read_other", title="Other read", domain="misc"),
    ]


def search_deps(c: Container, tools: list[ToolSpec], *, tool_search: bool) -> tuple[FakeCapabilities, Any]:
    fake = FakeCapabilities(tools)
    deps = replace(
        orch(c)._deps,
        capabilities=fake,
        registry=CapabilityRegistry(fake, c.clock),
        tool_search=tool_search,
    )
    return fake, deps


def search_context(c: Container, deps: Any, *, text: str = "where is my refund") -> TurnContext:
    return context(c, deps, tenant=allowed_tenant(c), text=text)


def failed(checks: list[Any]) -> list[str]:
    return [check.name for check in checks if not check.passed]


async def test_search_finds_a_tool_outside_the_shortlist(c: Container) -> None:
    fake, deps = search_deps(c, search_fixture(), tool_search=True)
    ctx = search_context(c, deps, text="I need help")
    menu = {t.name for t in (await build_view(ctx, None, [])).tools}
    assert "z_read_refund" not in menu  # cut by the cap

    found = await find_tools(ctx, FindTools(query="refund status", why="the refund tool is not listed"))
    shown = json.loads(found.result)
    assert [t["name"] for t in shown["tools"]][0] == "z_read_refund"
    assert shown["tools"][0]["arguments"] == {} and shown["tools"][0]["domain"] == "refunds"
    assert shown["total"] >= 1 and fake.calls == []  # metadata only: no tool call


async def test_search_result_carries_the_call_contract_and_fits_the_planners_view(c: Container) -> None:
    schema = {
        "type": "object",
        "properties": {f"field_{n}": {"type": "string", "description": "a value"} for n in range(3)},
    }
    tools = [
        tool(f"search_{n:02d}", title="A tool", description="x" * 400, input_schema=schema) for n in range(12)
    ]
    _fake, deps = search_deps(c, tools, tool_search=True)
    found = await find_tools(search_context(c, deps), FindTools(query="zzz"))
    shown = json.loads(found.result)
    assert len(found.result) <= MAX_RESULT_SHOWN == MAX_SEARCH_RESULT
    assert shown["tools"] and all(t["arguments"] == schema for t in shown["tools"])
    assert shown["truncated"] is True and len(shown["tools"]) <= TOOL_SEARCH_LIMIT


async def test_search_never_returns_a_disallowed_tool(c: Container) -> None:
    secret = tool("refund_secret", title="Refund secret", description="refund data")
    secret = secret.model_copy(update={"human_only": True})
    _fake, deps = search_deps(c, [*search_fixture(), secret], tool_search=True)
    found = await find_tools(search_context(c, deps), FindTools(query="refund secret"))
    assert "refund_secret" not in {t["name"] for t in json.loads(found.result)["tools"]}


def test_search_refuses_when_the_flag_is_off(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=False)
    checks = check_move(search_context(c, deps), FindTools(query="refund"), set())
    assert "tool_search_enabled" in failed(checks)


def test_search_is_limited_to_two_per_turn(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=True)
    ctx = search_context(c, deps)
    ctx.agent_steps.append(AgentStepRecord(move={"kind": "find_tools"}, result="one"))
    assert "tool_search_limit" not in failed(check_move(ctx, FindTools(query="refund"), set()))
    ctx.agent_steps.append(AgentStepRecord(move={"kind": "find_tools"}, result="two"))
    assert "tool_search_limit" in failed(check_move(ctx, FindTools(query="refund"), set()))


def test_the_new_moves_parse_from_the_planners_json() -> None:
    assert isinstance(parse_move({"kind": "find_tools", "query": "refund"}), FindTools)
    assert isinstance(parse_move({"kind": "focus_domain", "domain": "refunds"}), FocusDomain)


async def test_a_write_returned_by_search_is_still_refused_by_lookup(c: Container) -> None:
    write = tool("create_refund", kind="create", title="Create refund", description="refund the order")
    fake, deps = search_deps(c, [*search_fixture(), write], tool_search=True)
    ctx = search_context(c, deps)
    found = await find_tools(ctx, FindTools(query="create refund"))
    match = next(t for t in json.loads(found.result)["tools"] if t["name"] == "create_refund")
    assert match["kind"] == "write"
    read = await look_up(ctx, LookUp(tool=match["name"], arguments={}))
    assert read.refused and "tool_only_reads" in failed(read.checks)
    assert fake.calls == []  # a write is never reached through the read path


async def test_a_small_menu_is_the_same_with_the_flag_on(c: Container) -> None:
    tools = {t.name: t for t in [tool("verify_customer"), tool("get_order"), tool("create_refund", kind="create")]}
    assert [t.name for t in _shortlist(tools, ranked_ctx(c, tool_search=True))] == [
        "verify_customer",
        "get_order",
        "create_refund",
    ]


def test_scorers_rank_a_shared_fixture_identically() -> None:
    """The same fixture and weights the gateway's search_tools scorer uses (exact 100, prefix 60, name 15, title 8,
    description 2, capability/domain 5); the fixture is repeated in the tools-service suite when Code Mode lands."""
    tools = [
        tool("refund", title="Refund", description="a refund"),
        tool("refund_history", title="Refund history", description="past refunds"),
        tool("get_refund_status", title="Refund status", description="refund state"),
        tool("get_order", title="Order", description="one order"),
    ]
    assert [t.name for t in _rank_tools(tools, "refund")] == [
        "refund",
        "refund_history",
        "get_refund_status",
        "get_order",
    ]


async def test_search_then_lookup_runs_the_read(c: Container) -> None:
    fake, deps = search_deps(c, search_fixture(), tool_search=True)
    ctx = search_context(c, deps)
    found = await find_tools(ctx, FindTools(query="refund status"))
    first = json.loads(found.result)["tools"][0]

    read = await look_up(ctx, LookUp(tool=first["name"], arguments={}))  # arguments built from the result alone
    assert not read.refused and "14 days" in read.result
    assert [call.tool for call in fake.calls] == ["z_read_refund"]


async def test_the_loop_records_find_tools_then_look_up(c: Container) -> None:
    fake, _deps = search_deps(c, search_fixture(), tool_search=True)

    def decide(view: Any) -> Any:
        if not view.moves:
            return FindTools(query="refund status")
        last = view.moves[-1]
        if last.move["kind"] == "find_tools":
            return LookUp(tool=json.loads(last.result)["tools"][0]["name"], arguments={})
        return Reply(plan=ReplyPlan(decision=Decision.ANSWER, reply_key="greeting"))

    o = orch(
        c,
        planner=FunctionPlanner(decide),
        capabilities=fake,
        tenants=TenantRegistry({T: allowed_tenant(c)}),
        tool_search=True,
    )
    reply = await o.handle_turn(T, "conv-search", "I need help")
    trace = (await c.traces.for_conversation(T, "conv-search"))[-1]
    assert reply.decision is Decision.ANSWER
    assert [r.move["kind"] for r in trace.agent_steps] == ["find_tools", "look_up", "reply"]
    assert [call.tool for call in fake.calls] == ["z_read_refund"]


async def test_a_fully_cut_domain_is_visible_and_listable(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=True)
    ctx = search_context(c, deps, text="I need help")
    view = await build_view(ctx, None, [])
    assert "refunds" in view.domains  # built from the published list, not the capped menu
    assert "z_read_refund" not in {t.name for t in view.tools}

    listed = await focus_domain(ctx, FocusDomain(domain="refunds", why="the refund tool was cut"))
    assert not listed.refused and ctx.focus_domain == "refunds"
    assert json.loads(listed.result) == {
        "domain": "refunds",
        "tools": [{"name": "z_read_refund", "title": "Refund status"}],  # names and titles only
    }


async def test_focus_domain_narrows_the_next_menu_to_that_domain(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=True)
    ctx = search_context(c, deps, text="I need help")
    ctx.focus_domain = "general"
    focused = await build_view(ctx, None, [])
    assert focused.tools and all(t.domain == "general" for t in focused.tools)
    assert "z_read_refund" not in {t.name for t in focused.tools}


def test_focus_domain_refuses_an_unknown_domain_and_names_the_available_ones(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=True)
    checks = check_move(search_context(c, deps), FocusDomain(domain="billing"), set(), ("general", "refunds"))
    problem = next(c for c in checks if not c.passed)
    assert problem.name == "domain_is_published"
    assert "general" in problem.reason and "refunds" in problem.reason


def test_focus_domain_is_refused_when_the_flag_is_off(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=False)
    checks = check_move(search_context(c, deps), FocusDomain(domain="refunds"), set(), ("refunds",))
    assert "tool_domains_enabled" in failed(checks)


def test_the_focus_is_per_turn_never_stored_on_the_session(c: Container) -> None:
    _fake, deps = search_deps(c, search_fixture(), tool_search=True)
    first = search_context(c, deps)
    first.focus_domain = "refunds"
    second = search_context(c, deps)
    assert first.focus_domain == "refunds" and second.focus_domain is None
