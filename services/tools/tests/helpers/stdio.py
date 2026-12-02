"""Shared stdio fixture: a real service-desk backend, a real uvicorn process, and a real MCP client.

The MCP server is launched as a separate process with the official SDK client, exactly as the agent
spawns it. Tests import `desk`, `session`, `names` and `unpublished` from here so a second stdio test
file does not copy the subprocess fixture.
"""
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import AsyncExitStack, asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError

from conftest import ROOT
from fixtures.service_desk.app import VARIANTS
from helpers.desk import KEY
from helpers.publication import RevisingDesk
from tools_service.config import Settings
from tools_service.web import create_app


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(params=["base", "renamed"])
def desk(request, tmp_path):
    variant, port = request.param, free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ, FIXTURE_VARIANT=variant, FIXTURE_HARNESS_KEY=KEY, PYTHONPATH=str(ROOT))
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "fixtures.service_desk.app:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"], env=env, cwd=str(ROOT))
    backend, h = httpx.Client(base_url=base, timeout=10, trust_env=False), {"x-harness-key": KEY}
    for _ in range(100):
        try:
            if backend.get("/health").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.2)
    n = VARIANTS[variant]
    ctx = n["holder_id"]
    people = {name: backend.post("/_harness/accounts", json=dict(name=name), headers=h).json() for name in ("alice", "bob")}
    booking = {name: backend.post("/_harness/bookings", json=dict(account_id=a["id"]), headers=h).json() for name, a in people.items()}
    settings = Settings(_env_file=None, database_path=str(tmp_path / "mcp.db"), session_secret="test-secret",
                        connectors_file=str(tmp_path / "connectors.json"), sandbox_hosts=f"127.0.0.1:{port}")
    app = create_app(settings, RevisingDesk)
    app.state.service.providers.names = n
    client = TestClient(app).__enter__()
    biz = client.post("/api/v1/businesses", json=dict(name=f"Service desk ({variant}, MCP test)", description="Customers report problems with their bookings")).json()
    spec = client.post(f'/api/v1/businesses/{biz["id"]}/specifications', files={"file": ("openapi.json", backend.get("/openapi.json").content)}).json()
    identities = {name: dict(token=a["token"], scope="end_user", context={ctx: a["number"] if n["holder_int"] else a["id"]}) for name, a in people.items()}
    with open(settings.connectors_file, "w", encoding="utf-8") as f:
        json.dump(dict(connectors={"desk": dict(business_id=biz["id"], base_url=base, sandbox=True, context_fields=[ctx], identities=identities)}), f)
    d = SimpleNamespace(client=client, spec=spec, n=n, people=people, booking=booking, ctx=ctx, biz=biz["id"], settings=settings,
                        requests=lambda: backend.get("/_harness/state", headers=h).json()["requests"])
    yield d
    client.__exit__(None, None, None)
    proc.kill()
    proc.wait()


@asynccontextmanager
async def session(d, who, domain=None, code_mode=False):
    extra = ["--domain", domain] if domain else []
    if code_mode:
        extra.append("--code-mode")
    params = StdioServerParameters(command=sys.executable, cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(ROOT)),
                                   args=["-m", "tools_service.mcp_server", "--business-id", d.biz, "--identity", who, "--database", d.settings.database_path,
                                         "--connectors", d.settings.connectors_file, "--sandbox-hosts", d.settings.sandbox_hosts] + extra)
    async with AsyncExitStack() as stack:
        read, write = await stack.enter_async_context(stdio_client(params))
        s = await stack.enter_async_context(ClientSession(read, write))
        await s.initialize()
        yield s


async def names(s):
    return [t.name for t in (await s.list_tools()).tools]


async def unpublished(s, name, args):
    with pytest.raises(MCPError) as exc:
        await s.call_tool(name, args)
    assert exc.value.error.data == {"code": "tool_not_published"}
