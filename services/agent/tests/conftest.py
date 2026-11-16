import itertools
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from fastapi import FastAPI

from agent_service.adapters.simulated.shop import SimulatedShop
from agent_service.api.app import create_app
from agent_service.config import Settings
from agent_service.container import Container, build_container
from agent_service.contracts.tools import ToolCallRequest, ToolResult
from tests.support import make_settings

FIXED_TODAY = date(2026, 9, 28)  # the seeded demo data depends on this date


@pytest.fixture
def tenants_dir(tmp_path: Path) -> Path:
    """An empty tenant directory. Tests that need tenants write JSON files into it before building the container."""
    path = tmp_path / "tenants"
    path.mkdir()
    return path


@pytest.fixture
def settings(tenants_dir: Path, tmp_path: Path) -> Settings:
    return make_settings(tmp_path, backends="simulated", fixed_today=FIXED_TODAY, config_dir=tenants_dir)


@pytest.fixture
def container(settings: Settings) -> Container:
    """Simulated mode, the store from AGENT_STORE (memory by default), a clock fixed at 2026-09-28."""
    return build_container(settings)


@pytest.fixture
def app(container: Container) -> FastAPI:
    return create_app(container=container)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client talking to the app in-process, with the app lifespan running."""
    async with app.router.lifespan_context(app):
        # raise_app_exceptions=False: an unexpected error must come back as a 500 response, not as a test crash.
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            yield http


@pytest.fixture
def shop(container: Container) -> SimulatedShop:
    assert container.shop is not None
    return container.shop


@pytest.fixture
def call(shop: SimulatedShop) -> Callable[..., Awaitable[ToolResult]]:
    """call("get_order", {"order_id": "NS-20877"}): a call with fresh ids; policy=None omits the policy id.

    By default the call acts as the owner of the order/customer in the arguments (the real core only calls a shop
    after it verified the customer). Pass acting=<customer id> to impersonate a verified customer, or acting=None to
    make the call without a verified identity.
    """
    numbers = itertools.count(1)

    async def _call(
        tool: str,
        arguments: dict[str, Any] | None = None,
        *,
        actor: Literal["customer", "human"] = "customer",
        key: str | None = None,
        policy: str | None = "pol-1",
        approval: str | None = None,
        acting: str | None | Literal["auto"] = "auto",
    ) -> ToolResult:
        args = arguments or {}
        resolved = acting
        if resolved == "auto":
            order_id = args.get("order_id")
            if isinstance(order_id, str) and order_id:
                found = shop.order("shop_001", order_id)
                resolved = found["customer_id"] if found else None
            else:
                customer_id = args.get("customer_id")
                resolved = customer_id if isinstance(customer_id, str) and customer_id else None
        n = next(numbers)
        request = ToolCallRequest(
            request_id=f"req-{n}",
            tool=tool,
            arguments=args,
            idempotency_key=key or f"idem-{n}",
            policy_request_id=policy,
            approval_id=approval,
            actor=actor,
            acting_customer_id=resolved,
            acting_tenant_id="shop_001",
        )
        return await shop.call_tool("shop_001", request)

    return _call
