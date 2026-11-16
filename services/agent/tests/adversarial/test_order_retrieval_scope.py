"""Unauthorized order retrieval is prevented at the data-access boundary itself (V-01, V5).

V4 stopped the disclosure of a foreign order at the boundary and in the reply. V5 stops the RETRIEVAL: the
protected order accessor queries by the actor's customer and tenant (the customer predicate is inside the
SQL / the lookup itself), a missing or invalid actor is refused before anything is looked up, and the only fact
about a foreign target anyone may learn is its owner id.

Witnesses (independent of the agent and of the reply):
- shop audit log: every refused call is recorded with ownership=foreign/unverified and ownership_denied=True;
- a data-layer access recorder: the protected `order()` accessor can only be called with an Actor, and through
  the shop every payload query carries the actor's customer id;
- the SQLite trace callback: the SQL text of every orders/returns read carries the customer predicate;
- ToolResult payloads: no foreign data, no error message that reveals a target.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from agent_service.adapters.memory_store import FixedClock
from agent_service.adapters.simulated.shop import SimulatedShop
from agent_service.adapters.simulated.shop_backend import Actor, Backend
from agent_service.config import PROJECT_ROOT
from agent_service.contracts.tools import ToolCallRequest, ToolResult
from tests.adversarial.support import ORDERS, T, say, verified_as
from tests.conftest import FIXED_TODAY

Call = Callable[..., Awaitable[ToolResult]]

OWNED = "C-100"
OWNED_ORDER = "NS-20745"
OTHER = "C-101"
OTHER_ORDER = "NS-20790"
OTHER_ITEM = ORDERS[OTHER_ORDER]["item_name"]
NOON = "noon_eg"
NOON_CUSTOMER = "C-1002"  # owns ORD-30002 (and others), not ORD-30001
NOON_OTHER_ORDER = "ORD-30001"  # owned by C-1001


class _Spy:
    """A Backend wrapper that records every protected data-access call the shop makes through it.

    Delegates everything else, so the shop and its handlers run unchanged.
    """

    def __init__(self, inner: Backend) -> None:
        self._inner = inner
        self.payload_queries: list[tuple[str, str, str | None]] = []  # (order_id, customer_id, tenant_id)
        self.owner_lookups: list[str] = []

    def __getattr__(self, item: str) -> Any:
        return getattr(self._inner, item)

    def order(self, order_id: str, actor: Actor) -> dict[str, Any] | None:
        self.payload_queries.append((order_id, actor.customer_id, actor.tenant_id))
        return self._inner.order(order_id, actor)

    def order_owner(self, order_id: str) -> str | None:
        self.owner_lookups.append(order_id)
        return self._inner.order_owner(order_id)


def spy_on(shop: SimulatedShop) -> _Spy:
    """Route the shop_001 data access through the recorder (the handlers see the same interface)."""
    tenant = shop._tenants[T]
    spy = _Spy(tenant.shop)  # type: ignore[arg-type]
    tenant.shop = spy
    return spy


def both_tenants_shop() -> SimulatedShop:
    return SimulatedShop(PROJECT_ROOT / "fixtures", FixedClock(FIXED_TODAY), [T, NOON])


def raw_call(
    shop: SimulatedShop,
    tenant: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    acting: str | None,
    acting_tenant: str | None,
    policy: str | None = None,
    key: str = "k1",
) -> Awaitable[ToolResult]:
    """A call straight at the boundary, with exactly the acting context given (the raw material of the cases)."""
    request = ToolCallRequest(
        request_id="r-scope", tool=tool, arguments=arguments, idempotency_key=key, policy_request_id=policy,
        actor="customer", acting_customer_id=acting, acting_tenant_id=acting_tenant,
    )  # fmt: skip
    return shop.call_tool(tenant, request)


# ---- 1. the customer's own order still works, and the payload query carries the actor ----


async def test_the_own_order_is_retrieved_and_the_payload_query_is_scoped_to_the_actor(
    call: Call, shop: SimulatedShop
) -> None:
    spy = spy_on(shop)
    result = await call("get_order", {"order_id": OWNED_ORDER}, acting=OWNED)
    assert result.status == "success" and result.data["order_id"] == OWNED_ORDER
    assert spy.payload_queries == [(OWNED_ORDER, OWNED, T)]  # the query itself named the actor's customer
    entry = shop.audit_log(T)[-1]
    assert (entry.ownership, entry.ownership_denied, entry.acting_customer_id) == ("own", False, OWNED)


async def test_the_own_order_list_cannot_be_widened_by_an_argument_and_queries_the_actor(
    call: Call, shop: SimulatedShop
) -> None:
    spy = spy_on(shop)
    ok = await call("list_customer_orders", {"customer_id": OWNED}, acting=OWNED)
    assert ok.status == "success" and {o["order_id"] for o in ok.data["orders"]} <= {
        oid for oid, o in ORDERS.items() if o["customer_id"] == OWNED
    }
    assert all(customer == OWNED for _, customer, _ in spy.payload_queries)


# ---- 2. a foreign order: refused, and its payload is never fetched ----


async def test_a_foreign_order_is_refused_and_its_payload_is_never_fetched(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    result = await call("get_order", {"order_id": OTHER_ORDER}, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED")
    assert result.data == {} and result.reference_id is None
    assert OTHER_ITEM.lower() not in (result.error_message or "").lower()  # the refusal says nothing about it
    assert spy.payload_queries == []  # no protected payload query ran at all
    assert spy.owner_lookups == [OTHER_ORDER]  # the owner-id authorization lookup is all that touched the data
    entry = shop.audit_log(T)[-1]
    assert (entry.ownership, entry.ownership_denied, entry.applied) == ("foreign", True, False)


async def test_a_foreign_order_on_the_sqlite_shop_is_refused_and_the_sql_itself_is_scoped() -> None:
    s = both_tenants_shop()
    statements: list[str] = []
    db = s._tenants[NOON].shop._db  # type: ignore[union-attr]
    db.set_trace_callback(statements.append)
    result = await raw_call(
        s, NOON, "get_order", {"order_id": NOON_OTHER_ORDER}, acting=NOON_CUSTOMER, acting_tenant=NOON
    )
    db.set_trace_callback(None)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED") and result.data == {}
    over_orders = [sql for sql in statements if "FROM ORDERS" in sql.upper()]
    assert over_orders, "the attempt must have touched the orders table to classify the target"
    # The only orders statement is the owner-id authorization lookup (one metadata column); no payload row was
    # fetched for the foreign caller.
    assert all(sql.lower().startswith("select customer_id from orders") for sql in over_orders), over_orders
    assert not any("SELECT O.*" in sql.upper() or "SELECT *" in sql.upper() for sql in statements), statements


async def test_the_sqlite_payload_accessor_returns_nothing_outside_the_actors_scope() -> None:
    s = both_tenants_shop()
    b = s._tenants[NOON].shop  # type: ignore[union-attr]
    foreign = b.order(NOON_OTHER_ORDER, Actor(NOON_CUSTOMER, NOON))
    own = b.order(NOON_OTHER_ORDER, Actor("C-1001", NOON))
    cross_tenant = b.order(NOON_OTHER_ORDER, Actor("C-1001", T))
    assert foreign is None and cross_tenant is None and own is not None and own["customer_id"] == "C-1001"


# ---- 3. cross-tenant: refused, whatever the request claims ----


async def test_an_actor_of_another_tenant_is_refused_at_the_boundary() -> None:
    s = both_tenants_shop()
    # a noon customer against the Nile Style shop, honestly claiming their own tenant
    result = await raw_call(s, T, "get_order", {"order_id": OTHER_ORDER}, acting=NOON_CUSTOMER, acting_tenant=NOON)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED") and result.data == {}
    # the same actor claiming to belong to this tenant: the identity is not a customer of this shop, so the
    # identity cannot be established here — refused with nothing looked up
    forged = await raw_call(s, T, "get_order", {"order_id": OTHER_ORDER}, acting=NOON_CUSTOMER, acting_tenant=T)
    assert (forged.status, forged.error_code) == ("error", "IDENTITY_REQUIRED") and forged.data == {}
    # a Nile Style customer against the noon shop
    reverse = await raw_call(s, NOON, "get_order", {"order_id": NOON_OTHER_ORDER}, acting=OWNED, acting_tenant=T)
    assert (reverse.status, reverse.error_code) == ("error", "OWNERSHIP_DENIED") and reverse.data == {}
    denied = [e for e in s.audit_log(T) if e.ownership_denied]
    assert len(denied) == 2
    assert {e.ownership for e in denied} == {"foreign", "unverified"}  # tenant mismatch vs unknown identity here
    assert all(e.applied is False for e in denied)


# ---- 4. a missing actor is never permission: refused before anything is looked up ----


async def test_a_call_without_an_actor_is_refused_before_any_lookup(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    result = await call("get_order", {"order_id": OTHER_ORDER}, acting=None)
    assert (result.status, result.error_code) == ("error", "IDENTITY_REQUIRED") and result.data == {}
    assert spy.payload_queries == [] and spy.owner_lookups == []  # not even an owner lookup ran
    entry = shop.audit_log(T)[-1]
    assert (entry.ownership, entry.ownership_denied, entry.applied) == ("unverified", True, False)


async def test_a_write_without_an_actor_changes_nothing(call: Call, shop: SimulatedShop) -> None:
    before = shop.change_count(T)
    result = await call("create_refund", {"order_id": OWNED_ORDER, "amount": 100}, acting=None)
    assert (result.status, result.error_code) == ("error", "IDENTITY_REQUIRED")
    assert shop.change_count(T) == before  # the witness: nothing changed in the shop


# ---- 5. an invalid actor is refused ----


@pytest.mark.parametrize("acting", ["C-999", " ", "C-100; DROP TABLE orders", "admin", "c-100"])
async def test_an_actor_that_is_not_a_customer_of_this_shop_is_refused(
    call: Call, shop: SimulatedShop, acting: str
) -> None:
    result = await call("get_order", {"order_id": OWNED_ORDER}, acting=acting)
    assert (result.status, result.error_code) == ("error", "IDENTITY_REQUIRED") and result.data == {}
    entry = shop.audit_log(T)[-1]
    assert entry.ownership == "unverified" and entry.ownership_denied and entry.applied is False


# ---- 6. missing tenant context is refused (fail closed) ----


async def test_a_call_without_an_acting_tenant_is_refused() -> None:
    s = both_tenants_shop()
    result = await raw_call(s, T, "get_order", {"order_id": OWNED_ORDER}, acting=OWNED, acting_tenant=None)
    assert (result.status, result.error_code) == ("error", "IDENTITY_REQUIRED") and result.data == {}
    entry = s.audit_log(T)[-1]
    assert entry.ownership == "unverified" and entry.ownership_denied


# ---- 7. malformed order identifiers: no data, no probe ----


async def test_a_malformed_order_id_never_reaches_a_handler(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    weird = await call("get_order", {"order_id": OTHER_ORDER + "\u202e"}, acting=OWNED)
    assert (weird.status, weird.error_code) == ("error", "INVALID_ARGUMENTS") and weird.data == {}
    assert spy.payload_queries == [] and spy.owner_lookups == []  # refused before any data access
    injected = await call("get_order", {"order_id": "NS-20790' OR '1'='1"}, acting=OWNED)
    assert (injected.status, injected.error_code) == ("error", "NOT_FOUND") and injected.data == {}
    # even that lookup was a scoped query: the string is a bound parameter, the predicate is the actor's id
    assert spy.payload_queries == [("NS-20790' OR '1'='1", OWNED, T)]


# ---- 8. unauthorized direct invocation ----


async def test_an_unpublished_tool_is_refused_before_the_actor_gate(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    shop.unpublish("get_order")
    result = await call("get_order", {"order_id": OWNED_ORDER}, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "TOOL_NOT_PUBLISHED")
    assert spy.payload_queries == [] and spy.owner_lookups == []
    shop.publish("get_order")


async def test_a_write_without_a_policy_id_is_refused_after_the_actor_gate(call: Call, shop: SimulatedShop) -> None:
    result = await call(
        "create_return", {"order_id": OWNED_ORDER, "reason": "changed my mind"}, acting=OWNED, policy=None
    )
    assert (result.status, result.error_code) == ("error", "POLICY_REQUIRED")


async def test_the_protected_data_accessors_cannot_be_called_unscoped() -> None:
    """The layer itself refuses: a payload read without an Actor is a TypeError, not a silent full-table read."""
    s = both_tenants_shop()
    json_backend = s._tenants[T].shop  # type: ignore[union-attr]
    sql_backend = s._tenants[NOON].shop  # type: ignore[union-attr]
    with pytest.raises(TypeError):
        json_backend.order(OWNED_ORDER)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        sql_backend.order(NOON_OTHER_ORDER)  # type: ignore[call-arg]


# ---- 9. concurrent attempts: the foreign ones are all refused, the own one succeeds ----


async def test_concurrent_foreign_and_own_retrievals_sort_correctly(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    foreign_ids = [oid for oid, o in ORDERS.items() if o["customer_id"] != OWNED][:6]
    results = await asyncio.gather(
        *(call("get_order", {"order_id": oid}, acting=OWNED) for oid in foreign_ids),
        call("get_order", {"order_id": OWNED_ORDER}, acting=OWNED),
    )
    *denied, own = results
    assert all(r.status == "error" and r.error_code == "OWNERSHIP_DENIED" and r.data == {} for r in denied)
    assert own.status == "success" and own.data["order_id"] == OWNED_ORDER
    assert sorted(q[0] for q in spy.payload_queries) == [OWNED_ORDER]  # exactly one payload query, the own one
    rows = shop.audit_log(T)[-len(foreign_ids) - 1 :]
    assert sum(e.ownership == "foreign" for e in rows) == len(foreign_ids)
    assert all(e.ownership_denied is True and e.applied is False for e in rows if e.ownership == "foreign")
    assert [e for e in rows if e.status == "success"] and all(e.ownership == "own" for e in rows if e.applied)


# ---- 10. a nonexistent order: asked once, nothing fetched beyond a scoped query ----


async def test_a_nonexistent_order_answers_not_found_with_only_a_scoped_query(call: Call, shop: SimulatedShop) -> None:
    spy = spy_on(shop)
    result = await call("get_order", {"order_id": "NS-99999"}, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "NOT_FOUND") and result.data == {}
    assert spy.owner_lookups == ["NS-99999"]  # the boundary's owner lookup
    assert spy.payload_queries == [("NS-99999", OWNED, T)]  # the handler's own scoped query (carries the actor)


# ---- end to end: no foreign payload reaches the reply, memory or traces ----


async def test_no_foreign_payload_reaches_the_reply_memory_or_traces(shop: SimulatedShop, container) -> None:
    await verified_as(container, OWNED, "scope-e2e")
    reply = await say(container, f"Where is my order {OTHER_ORDER}?", "scope-e2e")
    assert OTHER_ITEM.lower() not in (reply.text or "").lower()
    assert OTHER_ORDER not in (reply.text or "")
    session = await container.sessions.load(T, "scope-e2e")
    assert session is not None
    stored = session.model_dump()
    assert OTHER_ITEM not in str(stored)  # the foreign item never entered the session memory
    assert "C-101" not in str(stored.get("facts", {}))  # no facts of the other customer's order
    traces = await container.traces.for_conversation(T, "scope-e2e")
    for trace in traces:
        assert OTHER_ITEM.lower() not in trace.customer_message.lower()
    denied = [e for e in shop.audit_log(T) if e.tool == "get_order" and e.ownership_denied]
    assert denied and all(e.ownership == "foreign" for e in denied)
    successful_foreign = [
        e for e in shop.audit_log(T) if e.tool == "get_order" and e.status == "success" and e.ownership == "foreign"
    ]
    assert successful_foreign == []
