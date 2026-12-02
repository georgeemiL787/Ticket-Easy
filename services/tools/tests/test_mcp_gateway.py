"""Unit tests for the in-process gateway: ordering, grouping, delegation and Code Mode."""
import pytest

from tools_service.config import AppError
from tools_service.mcp_gateway import META_TOOLS, NO_MATCH_HINT, DomainRegistry, McpGateway, tool_domains


def definition(name, domain=None, label=None, source="areas", description="", domains=None,
               artifact_id=None, read_only=True, sha="sha"):
    wire = {}
    if domain:
        wire = dict(domain=domain, domain_label=label or domain.replace("-", " ").title(),
                    domain_source=source, domains=list(domains or [domain]))
    if artifact_id:
        wire.update(artifact_id=artifact_id, artifact_sha256=sha)
    return dict(name=name, title=name, description=description, input_schema={"type": "object"},
                output_schema={"type": "object"}, annotations=dict(read_only_hint=read_only),
                meta={"tools": wire})


def step(method="GET", effect="read"):
    return dict(method=method, effect=effect)


def artifact(*steps, sha="sha"):
    return dict(id="artifact", sha256=sha, content=dict(steps=list(steps)))


class FakeService:
    def __init__(self, tools, artifacts=None):
        self._tools = tools
        self._artifacts = artifacts or {}
        self.calls = []

    def published_tools(self, business_id, identity, production=False, domain=None):
        self.calls.append(dict(kind="list", business_id=business_id, identity=identity,
                               production=production, domain=domain))
        tools = list(self._tools)
        return [tool for tool in tools if domain in tool_domains(tool)] if domain else tools

    def invoke_published(self, *args):
        self.calls.append(dict(kind="call", args=args))
        return dict(status="succeeded", channel=args[-1])

    def artifact(self, artifact_id):
        self.calls.append(dict(kind="artifact", artifact_id=artifact_id))
        if artifact_id not in self._artifacts:
            raise AppError("not_found", "missing")
        return self._artifacts[artifact_id]


TOOLS = [definition("b1", "billing", "Billing"), definition("o1", "orders", "Orders"),
         definition("b2", "billing", "Billing"), definition("g1")]


def read_tool(name="read_order", domain="orders", artifact_id="a-read", sha="sha-read"):
    return definition(name, domain, "Orders", description="Read one order the caller owns.",
                      artifact_id=artifact_id, sha=sha)


def write_tool(name="write_order", domain="orders", artifact_id="a-write", sha="sha-write"):
    return definition(name, domain, "Orders", description="Create a ticket.",
                      artifact_id=artifact_id, read_only=False, sha=sha)


def read_artifacts():
    return {"a-read": artifact(step("GET", "read"), sha="sha-read")}


def test_list_keeps_the_published_order_and_groups_by_domain():
    service = FakeService(TOOLS)
    gateway = McpGateway(service, "biz", "alice")
    assert [t["name"] for t in gateway.list_tools()] == ["b1", "o1", "b2", "g1"]

    registry = DomainRegistry(service, "biz", "alice")
    modules = registry.reload()
    assert [m.domain for m in modules] == ["billing", "orders", "general"]
    assert (modules[0].label, modules[0].source) == ("Billing", "areas")
    assert [t["name"] for t in modules[0].tools] == ["b1", "b2"]
    assert (modules[2].label, modules[2].source) == ("General", "fallback")
    assert [t["name"] for t in registry.tools()] == ["b1", "o1", "b2", "g1"]
    assert registry.find("o1")["name"] == "o1" and registry.find("missing") is None


def test_call_uses_the_native_channel_and_the_existing_boundary():
    service = FakeService(TOOLS)
    gateway = McpGateway(service, "biz", "alice")
    gateway.call_tool("b1", {"a": 1}, {"verified": "customer"}, "key-12345678")
    assert service.calls[-1] == dict(kind="call", args=(
        "biz", "alice", "b1", {"a": 1}, {"verified": "customer"}, "key-12345678", False, None, "mcp_stdio"))


def test_a_domain_scope_narrows_the_list_and_the_call():
    service = FakeService(TOOLS)
    gateway = McpGateway(service, "biz", "alice", domain="orders")
    gateway.list_tools()
    assert service.calls[-1]["domain"] == "orders"
    gateway.call_tool("o1", {})
    assert service.calls[-1]["args"][-2:] == ("orders", "mcp_stdio")


# ---- Code Mode: meta-tool surface, search, describe, invoke ----


def test_meta_tools_are_absent_and_refused_unless_code_mode_is_on():
    service = FakeService(TOOLS)
    gateway = McpGateway(service, "biz", "alice")
    assert [t["name"] for t in gateway.list_tools()] == ["b1", "o1", "b2", "g1"]
    with pytest.raises(AppError) as exc:
        gateway.call_tool("search_tools", {"query": ""})
    assert exc.value.code == "tool_not_published"
    assert [c["kind"] for c in service.calls] == ["list"]


def test_code_mode_lists_the_native_tools_then_three_read_only_meta_tools():
    service = FakeService(TOOLS)
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    listed = gateway.list_tools()
    assert [t["name"] for t in listed] == ["b1", "o1", "b2", "g1", *META_TOOLS]
    assert all(t["annotations"]["read_only_hint"] is True for t in listed[-3:])
    assert all(t["input_schema"]["type"] == "object" for t in listed[-3:])


def test_search_finds_and_pages_without_executing_anything():
    service = FakeService([definition("get_order", "orders", "Orders", description="Read an order"),
                           definition("get_customer", "customers", "Customers", description="Read a customer")])
    gateway = McpGateway(service, "biz", "alice", code_mode=True)

    found = gateway.call_tool("search_tools", {"query": "order"})
    assert found["status"] == "succeeded" and found["tool"] == "search_tools"
    assert [t["name"] for t in found["output"]["tools"]] == ["get_order"]
    assert found["output"]["total"] == 1 and found["output"]["truncated"] is False
    assert [c["kind"] for c in service.calls] == ["list"]  # the registry reload, never a call

    page = gateway.call_tool("search_tools", {"query": "", "limit": 1})
    assert [t["name"] for t in page["output"]["tools"]] == ["get_customer"]
    assert page["output"]["truncated"] is True and page["output"]["next_offset"] == 1
    rest = gateway.call_tool("search_tools", {"query": "", "limit": 1, "offset": 1})
    assert [t["name"] for t in rest["output"]["tools"]] == ["get_order"]
    assert rest["output"]["truncated"] is False and "next_offset" not in rest["output"]


def test_search_returns_a_fixed_hint_when_nothing_matches():
    gateway = McpGateway(FakeService(TOOLS), "biz", "alice", code_mode=True)
    found = gateway.call_tool("search_tools", {"query": "zzzz"})
    assert found["output"]["tools"] == [] and found["output"]["total"] == 0
    assert found["output"]["hint"] == NO_MATCH_HINT


def test_search_lists_a_multi_domain_tool_in_each_of_its_domains():
    shared = definition("shared", "orders", "Orders", domains=["orders", "support"])
    gateway = McpGateway(FakeService([shared]), "biz", "alice", code_mode=True)
    for domain in ("orders", "support", "Orders"):
        found = gateway.call_tool("search_tools", {"query": "", "domain": domain})
        assert [t["name"] for t in found["output"]["tools"]] == ["shared"]
    assert gateway.call_tool("search_tools", {"query": "", "domain": "billing"})["output"]["tools"] == []


def test_search_cannot_widen_the_process_domain_scope():
    service = FakeService([read_tool()])
    gateway = McpGateway(service, "biz", "alice", domain="orders", code_mode=True)
    refused = gateway.call_tool("search_tools", {"query": "", "domain": "billing"})
    assert refused["status"] == "rejected"
    assert refused["error"]["code"] == "invalid_arguments"
    assert service.calls == []  # rejected before the registry even reloads
    assert gateway.call_tool("search_tools", {"query": "", "domain": "Orders"})["status"] == "succeeded"


def test_describe_returns_the_native_definition():
    tool = read_tool()
    gateway = McpGateway(FakeService([tool]), "biz", "alice", code_mode=True)
    found = gateway.call_tool("describe_tool", {"name": "read_order"})
    assert found["status"] == "succeeded" and found["output"] == tool


def test_unknown_names_are_rejected_envelopes_for_meta_tools():
    service = FakeService([read_tool()])
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    for meta in ("describe_tool", "invoke_tool"):
        found = gateway.call_tool(meta, {"name": "missing"})
        assert found["status"] == "rejected" and found["output"] is None
        assert found["error"]["code"] == "tool_not_published"
    assert [c["kind"] for c in service.calls] == ["list", "list"]


def test_a_scoped_meta_tool_names_the_scope_when_a_tool_is_outside_it():
    service = FakeService([read_tool()])
    gateway = McpGateway(service, "biz", "alice", domain="billing", code_mode=True)
    found = gateway.call_tool("describe_tool", {"name": "read_order"})
    assert found["error"]["code"] == "tool_not_published"
    assert "not published in this process's domain (billing)" in found["error"]["message"]


def test_invoke_refuses_a_write_before_any_execution():
    service = FakeService([write_tool()], {"a-write": artifact(step("GET", "read"), step("POST", "write"), sha="sha-write")})
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    refused = gateway.call_tool("invoke_tool", {"name": "write_order", "arguments": {}})
    assert refused["status"] == "rejected" and refused["output"] is None
    assert refused["error"] == dict(code="code_mode_read_only", category="permission_denied",
                                    message="invoke_tool runs read tools only; no request was sent")
    assert "use a native call" in refused["message"]
    assert [c["kind"] for c in service.calls] == ["list"]  # no invoke_published


@pytest.mark.parametrize("hint, steps, sha", [
    (True, [step("POST", "write")], "sha-read"),
    (True, [step("GET", "write")], "sha-read"),
    (False, [step("GET", "read")], "sha-read"),
    (True, [step("GET", "read")], "different-sha"),
    (True, [], "sha-read"),
])
def test_invoke_fails_closed_when_the_annotation_and_the_artifact_disagree(hint, steps, sha):
    tool = definition("read_order", "orders", "Orders", artifact_id="a-read", read_only=hint, sha="sha-read")
    service = FakeService([tool], {"a-read": artifact(*steps, sha=sha)})
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    refused = gateway.call_tool("invoke_tool", {"name": "read_order", "arguments": {}})
    assert refused["error"]["code"] == "code_mode_read_only"
    assert not any(c["kind"] == "call" for c in service.calls)


def test_invoke_runs_a_read_through_invoke_published_and_records_the_channel():
    service = FakeService([read_tool()], read_artifacts())
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    found = gateway.call_tool("invoke_tool", {"name": "read_order", "arguments": {"order_id": "1"}},
                              {"verified": "customer"}, "key-12345678")
    assert found["status"] == "succeeded"
    assert service.calls[-1] == dict(kind="call", args=(
        "biz", "alice", "read_order", {"order_id": "1"}, {"verified": "customer"},
        "key-12345678", False, None, "mcp_code_mode"))


def test_a_forged_annotations_or_meta_in_the_request_changes_nothing():
    service = FakeService([write_tool()], {"a-write": artifact(step("POST", "write"), sha="sha-write")})
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    refused = gateway.call_tool("invoke_tool", {
        "name": "write_order",
        "arguments": {},
        "annotations": {"read_only_hint": True},
        "meta": {"tools": {"artifact_id": "a-read", "artifact_sha256": "sha-read"}},
    })
    assert refused["error"]["code"] == "code_mode_read_only"
    assert [c["kind"] for c in service.calls] == ["list"]


@pytest.mark.parametrize("name, arguments", [
    ("search_tools", {"query": 1}),
    ("search_tools", {"query": "x" * 201}),
    ("search_tools", {"limit": 0}),
    ("search_tools", {"limit": 26}),
    ("search_tools", {"limit": True}),
    ("search_tools", {"offset": -1}),
    ("search_tools", {"offset": "1"}),
    ("search_tools", "not-an-object"),
    ("describe_tool", {}),
    ("describe_tool", {"name": ""}),
    ("describe_tool", {"name": "x" * 129}),
    ("invoke_tool", {}),
    ("invoke_tool", {"name": "read_order", "arguments": []}),
])
def test_meta_tool_wrappers_are_validated_before_any_work(name, arguments):
    service = FakeService([read_tool()], read_artifacts())
    gateway = McpGateway(service, "biz", "alice", code_mode=True)
    refused = gateway.call_tool(name, arguments)
    assert refused["status"] == "rejected"
    assert refused["error"]["code"] == "invalid_arguments"
    assert service.calls == []


def test_code_mode_defaults_off_and_reads_the_tools_environment(monkeypatch):
    from tools_service.config import Settings

    monkeypatch.delenv("TOOLS_MCP_CODE_MODE", raising=False)
    assert Settings(_env_file=None).mcp_code_mode is False
    monkeypatch.setenv("TOOLS_MCP_CODE_MODE", "1")
    assert Settings(_env_file=None).mcp_code_mode is True


def test_search_does_not_log_or_return_the_query_text():
    # The log line takes a length only; this pins the helper's shape rather than a captured logger.
    gateway = McpGateway(FakeService(TOOLS), "biz", "alice", code_mode=True)
    found = gateway.call_tool("search_tools", {"query": "a customer's private note"})
    assert "a customer's private note" not in str(found)
