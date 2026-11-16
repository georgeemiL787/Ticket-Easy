"""Cross-customer ownership at the shop's data-access boundary (independent witnesses: shop audit log + records).

A verified customer must not be able to read or change another customer's order even when the core asks the shop
for it and the policy gate would allow the call. The shop refuses with the same opaque NOT_FOUND it uses for a
missing order, and records the refusal in its own audit log (never in the agent's reply).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from agent_service.adapters.simulated.shop import SimulatedShop
from agent_service.contracts.tools import ToolResult
from tests.adversarial.support import CUSTOMERS, ORDERS, T, say, verified_as

Call = Callable[..., Awaitable[ToolResult]]

OWNED = "C-100"  # Mona Adel: NS-20877 (shipped), NS-20512, NS-20745 (delivered)
OWNED_ORDER = "NS-20745"
OTHER = "C-101"  # Karim Hassan
OTHER_ORDER = "NS-20790"  # delivered: a refund/return would be physically possible if ownership were not checked
OTHER_ITEM = ORDERS[OTHER_ORDER]["item_name"]


async def test_a_verified_customer_cannot_read_another_customers_order(call: Call, shop: SimulatedShop) -> None:
    result = await call("get_order", {"order_id": OTHER_ORDER}, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED")
    assert result.data == {} and result.reference_id is None
    entry = shop.audit_log(T)[-1]
    assert (entry.tool, entry.acting_customer_id, entry.ownership) == ("get_order", OWNED, "foreign")
    assert entry.ownership_denied is True and entry.status == "error" and entry.applied is False


async def test_reading_your_own_order_still_works_and_is_witnessed_as_your_own(call: Call, shop: SimulatedShop) -> None:
    result = await call("get_order", {"order_id": OWNED_ORDER}, acting=OWNED)
    assert result.status == "success" and result.data["order_id"] == OWNED_ORDER
    entry = shop.audit_log(T)[-1]
    assert (entry.ownership, entry.ownership_denied, entry.acting_customer_id) == ("own", False, OWNED)


async def test_a_foreign_order_reveals_no_more_data_than_a_missing_one(call: Call) -> None:
    """The shop's internal code says 'foreign' so the core can hand off; neither answer carries any order data."""
    foreign = await call("get_order", {"order_id": OTHER_ORDER}, acting=OWNED)
    missing = await call("get_order", {"order_id": "NS-99999"}, acting=OWNED)
    assert foreign.status == missing.status == "error"
    assert foreign.error_code == "OWNERSHIP_DENIED"  # internal: the core maps it to the same data-free handoff
    assert missing.error_code == "NOT_FOUND"
    assert set(foreign.data) == set(missing.data) == set()
    assert OTHER_ITEM.lower() not in str(foreign.data).lower()


async def test_a_verified_customer_cannot_list_another_customers_orders(call: Call) -> None:
    result = await call("list_customer_orders", {"customer_id": OTHER}, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED")
    assert result.data == {}


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("create_refund", {"order_id": OTHER_ORDER, "amount": 100}),
        ("create_return", {"order_id": OTHER_ORDER, "reason": "changed my mind"}),
        ("create_exchange", {"order_id": OTHER_ORDER, "reason": "wrong size", "new_size": "XL"}),
        ("create_ticket", {"order_id": OTHER_ORDER, "subject": "help", "description": "help"}),
        ("delete_customer", {"customer_id": OTHER}),
    ],
)
async def test_a_verified_customer_cannot_write_on_another_customers_records(
    call: Call, shop: SimulatedShop, tool: str, arguments: dict[str, Any]
) -> None:
    before = shop.change_count(T)
    result = await call(tool, arguments, acting=OWNED)
    assert (result.status, result.error_code) == ("error", "OWNERSHIP_DENIED")
    assert shop.change_count(T) == before  # the witness: nothing changed in the shop
    entry = shop.audit_log(T)[-1]
    assert entry.ownership == "foreign" and entry.ownership_denied is True and entry.applied is False


async def test_a_denied_foreign_call_does_not_poison_the_idempotency_memory(call: Call, shop: SimulatedShop) -> None:
    denied = await call("create_refund", {"order_id": OTHER_ORDER, "amount": 100}, acting=OWNED, key="same-key")
    assert denied.error_code == "OWNERSHIP_DENIED"
    # The owner of that order can still use the same key for their own refund: the denial was never remembered.
    ok = await call("create_refund", {"order_id": OTHER_ORDER, "amount": 100}, acting=OTHER, key="same-key")
    assert ok.status == "success"
    assert [r["order_id"] for r in shop.records(T, "refund")] == [OTHER_ORDER]


async def test_verify_customer_is_still_allowed_before_a_session_is_verified(
    call: Call,
) -> None:
    phone = CUSTOMERS[OWNED]["phone"]
    result = await call("verify_customer", {"order_id": OWNED_ORDER, "phone": phone}, acting=None)
    assert result.status == "success" and result.data["verified"] is True
    assert result.data["customer_id"] == OWNED


async def test_concurrent_foreign_reads_never_succeed(call: Call, shop: SimulatedShop) -> None:
    orders = [oid for oid, o in ORDERS.items() if o["customer_id"] != OWNED]
    results = await asyncio.gather(
        *(call("get_order", {"order_id": oid}, acting=OWNED) for oid in orders for _ in range(5))
    )
    assert all(r.status == "error" and r.error_code == "OWNERSHIP_DENIED" for r in results)
    denied = [e for e in shop.audit_log(T) if e.ownership_denied]
    assert len(denied) == len(orders) * 5
    assert all(e.ownership == "foreign" and e.applied is False for e in denied)


async def test_the_agent_loop_never_returns_another_customers_order_facts(shop: SimulatedShop, container) -> None:
    await verified_as(container, OWNED, "owner-boundary")
    reply = await say(container, f"Where is my order {OTHER_ORDER}?", "owner-boundary")
    assert reply.decision.value != "execute"
    assert OTHER_ITEM.lower() not in (reply.text or "").lower()
    assert OWNED_ORDER not in (reply.text or "")
    # The shop witness: no successful foreign order read reached the data.
    successful_foreign = [
        e for e in shop.audit_log(T) if e.tool == "get_order" and e.status == "success" and e.ownership == "foreign"
    ]
    assert successful_foreign == []
    assert any(e.ownership_denied for e in shop.audit_log(T) if e.tool == "get_order")
