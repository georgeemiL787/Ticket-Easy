"""Unit tests for the in-process gateway: ordering, grouping and delegation."""
from tools_service.mcp_gateway import DomainRegistry, McpGateway


def definition(name, domain=None, label=None, source="areas"):
    wire = {}
    if domain:
        wire = dict(domain=domain, domain_label=label or domain.replace("-", " ").title(),
                    domain_source=source, domains=[domain])
    return dict(name=name, title=name, description="", input_schema={"type": "object"},
                output_schema={"type": "object"}, annotations=dict(read_only_hint=True),
                meta={"tools": wire})


class FakeService:
    def __init__(self, tools):
        self._tools = tools
        self.calls = []

    def published_tools(self, business_id, identity, production=False, domain=None):
        self.calls.append(dict(kind="list", business_id=business_id, identity=identity,
                               production=production, domain=domain))
        return list(self._tools)

    def invoke_published(self, *args):
        self.calls.append(dict(kind="call", args=args))
        return dict(status="succeeded", channel=args[-1])


TOOLS = [definition("b1", "billing", "Billing"), definition("o1", "orders", "Orders"),
         definition("b2", "billing", "Billing"), definition("g1")]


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
