"""The agent's tool menu: the old shortlist when the flag is off, and the ranked one when it is on.

Phase 6 carries a publication's domain onto the ToolSpec and the menu, and ranks the menu deterministically behind
AGENT_TOOL_SEARCH. The find-tools move and the domain focus are phase 7; the flag is never turned on by default.
"""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from agent_service.agent.reads import SHORTLIST_OVER, _shortlist, build_view, domains_of
from agent_service.container import Container
from agent_service.contracts.tools import ToolSpec
from agent_service.domain.session import SessionState
from agent_service.domain.tenant import IntentSpec
from agent_service.turn.context import TurnContext
from agent_service.turn.handler import Orchestrator

T = "shop_001"
NOW = datetime(2026, 9, 28, 12, 0)


def tool(name: str, *, kind: str = "read", domain: str = "", description: str = "", title: str = "") -> ToolSpec:
    return ToolSpec(
        name=name, capability=name, title=title, description=description, operation_kind=kind, domain=domain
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


def orch(c: Container) -> Orchestrator:
    return Orchestrator(
        clock=c.clock, tenants=c.tenants, sessions=c.sessions, traces=c.traces, cases=c.cases,
        capabilities=c.capabilities,
    )  # fmt: skip


def context(c: Container, deps: Any) -> TurnContext:
    session = SessionState(tenant_id=T, conversation_id="conv-search", created_at=NOW, updated_at=NOW)
    return TurnContext(
        deps=deps,
        tenant=c.tenants.get(T),
        session=session,
        text="where is my order",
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
