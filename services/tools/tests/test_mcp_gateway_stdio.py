"""The gateway extraction changes nothing on the wire when no flag is set.

The full behavior (identity, access checks, disable, restart) stays in `test_mcp_stdio.py`; this
file pins the baseline the refactor must preserve: the same native list, no meta-tools, and the
same `mcp_stdio` audit channel.
"""
import anyio

from tools_service import publishing
from helpers.desk import arguments, generated, review_and_build
from helpers.publication import publish, with_evidence
from helpers.stdio import desk, session

META_TOOLS = {"search_tools", "describe_tool", "invoke_tool"}


def test_no_flags_lists_and_calls_the_native_tools_only(desk):
    d = desk
    pid = generated(d)
    a = review_and_build(d, pid)
    name = publishing.tool_name(a["id"], a["content"])
    with_evidence(d, a["id"])
    publish(d, a["id"])
    booking = arguments(d, "alice")

    async def scenario():
        async with session(d, "alice") as alice:
            listed = (await alice.list_tools()).tools
            assert [t.name for t in listed] == [name]
            assert {t.name for t in listed}.isdisjoint(META_TOOLS)
            assert listed[0].meta["tools"]["domain"]
            before = len(d.requests())
            ok = await alice.call_tool(name, booking)
            assert ok.is_error is False and len(d.requests()) == before + 1

    anyio.run(scenario)
    audit = d.client.get(f"/api/v1/artifacts/{a['id']}").json()["executions"]
    mcp = [e for e in audit if e["mode"] == "mcp_sandbox"]
    assert mcp and all(e["report"]["channel"] == "mcp_stdio" for e in mcp)
