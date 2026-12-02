"""The gateway extraction changes nothing on the wire when no flag is set.

The full behavior (identity, access checks, disable, restart) stays in `test_mcp_stdio.py`; this
file pins the baseline the refactor must preserve: the same native list, no meta-tools, and the
same `mcp_stdio` audit channel. The tests below add the opt-in `--domain` scope, its parser and
warning helpers, and the opt-in read-only Code Mode meta-tools.
"""
import anyio
import pytest
from mcp.shared.exceptions import MCPError

from tools_service import mcp_server, publishing
from helpers.desk import arguments, generated, review_and_build
from helpers.publication import publish, read_evidence, read_only_artifact, with_evidence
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


def published_write(d):
    pid = generated(d)
    artifact = review_and_build(d, pid)
    name = publishing.tool_name(artifact["id"], artifact["content"])
    with_evidence(d, artifact["id"])
    publication = publish(d, artifact["id"]).json()
    return artifact, name, publication


def test_code_mode_lists_the_native_tools_then_the_meta_tools(desk):
    d = desk
    _, name, _ = published_write(d)

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            listed = (await alice.list_tools()).tools
            assert [t.name for t in listed] == [name, "search_tools", "describe_tool", "invoke_tool"]
            assert all(t.annotations.read_only_hint is True for t in listed[-3:])
            assert all(t.input_schema["type"] == "object" for t in listed[-3:])

    anyio.run(scenario)


def test_search_and_describe_return_published_tools_without_executing(desk):
    d = desk
    artifact, name, _ = published_write(d)
    before = len(d.requests())

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            found = await alice.call_tool("search_tools", {"query": name})
            assert found.is_error is False
            output = found.structured_content["output"]
            assert [tool["name"] for tool in output["tools"]] == [name]
            assert output["total"] == 1 and output["truncated"] is False
            assert output["tools"][0]["domain"]
            assert output["tools"][0]["kind"] == "write"
            described = await alice.call_tool("describe_tool", {"name": name})
            assert described.is_error is False
            tool = described.structured_content["output"]
            assert tool["name"] == name
            assert tool["input_schema"] == publishing.json_schema(artifact["content"]["input_schema"])
            assert tool["meta"]["tools"]["artifact_sha256"] == artifact["sha256"]
            assert tool["meta"]["tools"]["domain"]

    anyio.run(scenario)
    assert len(d.requests()) == before


def test_invoke_write_is_refused_without_a_request(desk):
    d = desk
    _, name, _ = published_write(d)
    booking = arguments(d, "alice")
    before = len(d.requests())

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            refused = await alice.call_tool("invoke_tool", {"name": name, "arguments": booking})
            assert refused.is_error is True
            assert refused.structured_content["status"] == "rejected"
            assert refused.structured_content["error"]["code"] == "code_mode_read_only"
            assert "no request was sent" in refused.structured_content["error"]["message"]

    anyio.run(scenario)
    assert len(d.requests()) == before


def test_a_disabled_publication_disappears_from_search_and_invoke(desk):
    d = desk
    _, name, publication = published_write(d)

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            found = await alice.call_tool("search_tools", {"query": name})
            assert [tool["name"] for tool in found.structured_content["output"]["tools"]] == [name]
            assert d.client.post(f'/api/v1/publications/{publication["id"]}/disable',
                                 json=dict(note="code mode withdrawal")).json()["status"] == "disabled"
            gone = await alice.call_tool("search_tools", {"query": name})
            assert gone.structured_content["output"]["tools"] == []
            assert gone.structured_content["output"]["total"] == 0
            refused = await alice.call_tool("invoke_tool", {"name": name, "arguments": arguments(d, "alice")})
            assert refused.is_error is True
            assert refused.structured_content["error"]["code"] == "tool_not_published"

    anyio.run(scenario)


def test_code_mode_off_refuses_meta_tool_names(desk):
    d = desk

    async def scenario():
        async with session(d, "alice") as alice:
            assert await names(alice) == []
            with pytest.raises(MCPError) as exc:
                await alice.call_tool("search_tools", {"query": ""})
            assert exc.value.error.data == {"code": "tool_not_published"}

    anyio.run(scenario)


def test_native_unknown_is_an_mcp_error_and_meta_unknown_is_an_envelope(desk):
    d = desk

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            with pytest.raises(MCPError) as exc:
                await alice.call_tool("no_such_tool", {})
            assert exc.value.error.data == {"code": "tool_not_published"}
            described = await alice.call_tool("describe_tool", {"name": "no_such_tool"})
            assert described.is_error is True
            assert described.structured_content["status"] == "rejected"
            assert described.structured_content["error"]["code"] == "tool_not_published"

    anyio.run(scenario)


def test_invoke_read_runs_through_the_publication_and_records_its_channel(desk):
    d = desk
    artifact = read_only_artifact(d)
    name = publishing.tool_name(artifact["id"], artifact["content"])
    read_evidence(d, artifact)
    publish(d, artifact["id"])
    booking = dict(booking_reference=d.booking["alice"]["ref"])

    async def scenario():
        async with session(d, "alice", code_mode=True) as alice:
            result = await alice.call_tool("invoke_tool", {"name": name, "arguments": booking})
            assert result.is_error is False
            assert result.structured_content["status"] == "succeeded"
            assert result.structured_content["environment"] == "sandbox"
            assert isinstance(result.structured_content["output"]["booking"], dict)
            assert result.structured_content["output"]["booking"]

    anyio.run(scenario)
    executions = d.client.get(f"/api/v1/artifacts/{artifact['id']}").json()["executions"]
    mcp = [e for e in executions if e["mode"] == "mcp_sandbox"]
    assert mcp and mcp[-1]["report"]["channel"] == "mcp_code_mode" and mcp[-1]["identity"] == "alice"
    assert mcp[-1]["report"]["trace"][0]["method"] == "GET"
    assert mcp[-1]["report"]["trace"][0]["outcome"] == "succeeded"
