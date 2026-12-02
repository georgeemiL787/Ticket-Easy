"""Real MCP client over stdio against the real server process, for both service-desk variants.

REAL: the official SDK client launches `python -m tools_service.mcp_server`; the fixture runs as a separate
uvicorn process and the executor reaches it over HTTP. Backend state is read through the fixture's
harness routes, independently of the tools service.
AUTHORED / sandbox-only: proposals come from the authored test substitute (no model call), every review
and publication is a labeled sandbox-only decision, and all records live in a temporary database.
"""
import json
import anyio
from tools_service import publishing
from helpers.desk import KEY, LABEL, arguments, current, generated, review_and_build
from helpers.publication import publish, revise, with_evidence
from helpers.stdio import desk, names, session, unpublished


def test_published_artifact_through_the_real_sdk_client(desk):
    d = desk
    pid = generated(d)
    a = review_and_build(d, pid)
    name = publishing.tool_name(a["id"], a["content"])
    alice_booking = arguments(d, "alice")

    async def scenario():
        async with session(d, "alice") as alice:
            # Built and approved is not published: nothing is listed and a call by name is refused.
            assert await names(alice) == []
            await unpublished(alice, name, alice_booking)
            assert publish(d, a["id"]).json()["code"] == "publication_not_allowed"
            with_evidence(d, a["id"])
            pub = publish(d, a["id"]).json()
            # Re-listing picks up the new publication without restarting the server.
            [tool] = (await alice.list_tools()).tools
            assert tool.name == name and tool.title == a["content"]["name"] and tool.annotations.read_only_hint is False
            assert tool.input_schema == publishing.json_schema(a["content"]["input_schema"])
            assert set(tool.input_schema["properties"]) == {"booking_reference", "category", "details"} and tool.input_schema["additionalProperties"] is False
            assert tool.meta["tools"]["artifact_sha256"] == a["sha256"] and tool.meta["tools"]["production_ready"] is False
            assert tool.meta["tools"]["domain"] and tool.meta["tools"]["domain_source"] in ("areas", "tags", "fallback", "stored")
            assert tool.output_schema["properties"]["output"]["anyOf"][0]["properties"] == {"ticket": a["content"]["output_schema"]["properties"]["ticket"]}

            before = len(d.requests())
            ok = await alice.call_tool(name, alice_booking)
            filed = d.requests()
            assert ok.is_error is False and len(filed) == before + 1
            assert ok.structured_content["output"] == {"ticket": filed[-1]["ticket"]} and filed[-1]["filed_by"] == d.people["alice"]["id"]
            assert ok.structured_content["artifact"]["proposal_version"] == 1 and ok.structured_content["execution_id"]

            missing = await alice.call_tool(name, {k: v for k, v in alice_booking.items() if k != "category"})
            extra = await alice.call_tool(name, dict(alice_booking, priority="high"))
            assert missing.is_error and missing.structured_content["error"]["errors"] == ["category: required"]
            assert extra.is_error and extra.structured_content["error"]["errors"] == ["priority: unknown argument"]
            # Identity or credentials supplied as arguments never select a caller.
            for injected in (dict(identity="bob"), dict(token=d.people["bob"]["token"]), {d.ctx: d.people["bob"]["id"]}, dict(credential="bob")):
                r = await alice.call_tool(name, dict(alice_booking, **injected))
                assert r.is_error and r.structured_content["status"] == "rejected" and r.structured_content["error"]["code"] == "invalid_arguments"
            assert len(d.requests()) == before + 1

            async with session(d, "bob") as bob:
                assert await names(bob) == [name]
                denied = await bob.call_tool(name, alice_booking)
                assert denied.is_error and denied.structured_content["status"] == "failed"
                assert denied.structured_content["error"]["code"] == "blocked_by_access_check" and denied.structured_content["output"] is None
                assert denied.structured_content["writes"] == [dict(step_id="s2", write_state="not_attempted")]
            assert len(d.requests()) == before + 1

            # Disabling takes effect for a client that still holds the old tool list; no restart.
            assert d.client.post(f'/api/v1/publications/{pub["id"]}/disable', json=dict(note=LABEL + "withdrawn")).json()["status"] == "disabled"
            await unpublished(alice, name, alice_booking)
            assert await names(alice) == []
            assert d.client.post(f"/api/v1/artifacts/{a['id']}/publications", json=dict(note=LABEL + "again")).json()["id"] != pub["id"]

        # Publication persists across a server restart.
        async with session(d, "alice") as alice:
            assert await names(alice) == [name]
            assert (await alice.call_tool(name, alice_booking)).is_error is False
            count = len(d.requests())
            # Changed enforcement: the existing tool stops working at once and is no longer listed.
            config = {r["id"]: dict(mechanism="delegated_user_credential") for r in current(d, pid)["requirements"] if r["kind"] == "caller_access"}
            assert d.client.post(f"/api/v1/proposals/{pid}/enforcement", json=dict(connector_id="desk", enforcement=config)).status_code == 200
            stale = await alice.call_tool(name, alice_booking)
            assert stale.is_error and stale.structured_content["error"]["code"] == "enforcement_not_current" and stale.structured_content["execution_id"]
            assert await names(alice) == [] and len(d.requests()) == count

            # A new build needs its own passing tests before it can be published.
            b = review_and_build_again(d, pid)
            assert publish(d, b["id"]).json()["code"] == "publication_not_allowed"
            with_evidence(d, b["id"])
            publish(d, b["id"])
            new_name = publishing.tool_name(b["id"], b["content"])
            assert await names(alice) == [new_name] and new_name != name
            assert (await alice.call_tool(new_name, alice_booking)).is_error is False
            count = len(d.requests())
            # Superseded approval: a new proposal version blocks the published tool.
            revise(d, pid)
            stale = await alice.call_tool(new_name, alice_booking)
            assert stale.is_error and stale.structured_content["error"]["code"] == "approval_not_current"
            assert await names(alice) == [] and len(d.requests()) == count

    anyio.run(scenario)
    audit = d.client.get(f"/api/v1/artifacts/{a['id']}").json()["executions"]
    mcp = [e for e in audit if e["mode"] == "mcp_sandbox"]
    assert mcp and all(e["report"]["channel"] == "mcp_stdio" and e["report"]["publication_id"] for e in mcp)
    text = json.dumps(audit)
    assert all(s not in text for s in (d.people["alice"]["token"], d.people["bob"]["token"], KEY)) and "SR-0001" not in text


def review_and_build_again(d, pid):
    """sandbox-only review of the replacement enforcement for the same approved version, then a rebuild."""
    config = {r["id"]: dict(mechanism="delegated_user_credential") if r["kind"] == "caller_access" else
              dict(mechanism="response_field_matches_context", step_id="s1", response_status="200", pointer=f'/{d.n["lookup_env"]}/{d.n["record"]}/{d.n["holder"]}/{d.n["holder_id"]}',
                   context_field=d.ctx, comparison="equals", check_point="after_step") for r in current(d, pid)["requirements"]}
    e = d.client.post(f"/api/v1/proposals/{pid}/enforcement", json=dict(connector_id="desk", enforcement=config)).json()
    d.client.post(f'/api/v1/enforcement/{e["id"]}/review', json=dict(note=LABEL + "enforcement review"))
    r = d.client.post(f"/api/v1/proposals/{pid}/artifacts", json=dict(connector_id="desk"))
    assert r.status_code == 200, r.text
    return r.json()
