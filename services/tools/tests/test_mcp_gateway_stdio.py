"""The gateway extraction changes nothing on the wire when no flag is set.

The full behavior (identity, access checks, disable, restart) stays in `test_mcp_stdio.py`; this
file pins the baseline the refactor must preserve: the same native list, no meta-tools, and the
same `mcp_stdio` audit channel. The tests below add the opt-in `--domain` scope and its parser and
warning helpers.
"""
import anyio
import pytest

from tools_service import mcp_server, publishing
from helpers.desk import arguments, generated, review_and_build
from helpers.publication import publish, with_evidence
from helpers.stdio import desk, names, session, unpublished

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


def test_the_domain_flag_scopes_the_list_and_the_call(desk):
    d = desk
    pid = generated(d)
    a = review_and_build(d, pid)
    name = publishing.tool_name(a["id"], a["content"])
    with_evidence(d, a["id"])
    publish(d, a["id"])
    domain = d.client.get("/api/v1/publications", params=dict(business_id=d.biz)).json()[0]["domain"]
    booking = arguments(d, "alice")

    async def scenario():
        async with session(d, "alice", domain=domain) as alice:
            listed = (await alice.list_tools()).tools
            assert [t.name for t in listed] == [name]
            before = len(d.requests())
            ok = await alice.call_tool(name, booking)
            assert ok.is_error is False and len(d.requests()) == before + 1
        async with session(d, "alice", domain="not-" + domain) as outsider:
            assert await names(outsider) == []
            before = len(d.requests())
            await unpublished(outsider, name, booking)
            assert len(d.requests()) == before

    anyio.run(scenario)


def test_a_punctuation_only_domain_is_a_parser_error():
    with pytest.raises(SystemExit) as exc:
        mcp_server.main(["--business-id", "b", "--identity", "i", "--domain", "---"])
    assert exc.value.code == 2


def test_known_domains_counts_every_membership_not_only_the_primary():
    tool = dict(name="t", meta=dict(tools=dict(domain="bookings", domains=["bookings", "requests"])))
    assert mcp_server._known_domains([tool]) == {"bookings", "requests"}
    assert mcp_server._known_domains([dict(name="u")]) == {"general"}
