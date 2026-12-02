"""In-process MCP gateway: one process, one identity, the published tools grouped by domain.

The gateway replaces the handler bodies that used to live in `mcp_server.py`. It holds no
credentials, no executor and no authority of its own: every list and every call goes back through
`Service.published_tools` / `Service.invoke_published`, which re-check the publication, the
identity and the enforcement configuration on each request. A domain is a discovery label, never
an authorization boundary.
"""
import logging
from dataclasses import dataclass

log = logging.getLogger("tools_service.mcp_gateway")

FALLBACK_DOMAIN = "general"


@dataclass(frozen=True)
class DomainModule:
    """One domain's published tool definitions and the label the wire metadata carries."""

    domain: str
    label: str
    source: str
    tools: tuple[dict, ...]


def wire_meta(tool):
    """The `_meta.tools` dict of one MCP tool definition; `{}` when it is absent."""
    return ((tool.get("meta") or {}).get("tools")) or {}


class DomainRegistry:
    """Per-request reader of the published tool list, grouped into domain modules.

    The snapshot is rebuilt for every request; it is never cached across requests. A disabled
    publication or a changed annotation is therefore visible immediately.
    """

    def __init__(self, service, business_id, identity, production=False, only=None):
        self.service = service
        self.business_id = business_id
        self.identity = identity
        self.production = production
        self.only = only
        self._tools = []

    def reload(self):
        """Re-read the published list and return one `DomainModule` per domain, first seen first."""
        self._tools = self.service.published_tools(self.business_id, self.identity, self.production, domain=self.only)
        grouped = {}
        for tool in self._tools:
            meta = wire_meta(tool)
            domain = meta.get("domain") or FALLBACK_DOMAIN
            module = grouped.get(domain)
            if module is None:
                module = grouped[domain] = dict(
                    label=meta.get("domain_label") or domain.replace("-", " ").title(),
                    source=meta.get("domain_source") or "fallback",
                    tools=[],
                )
            module["tools"].append(tool)
        return [DomainModule(domain, m["label"], m["source"], tuple(m["tools"])) for domain, m in grouped.items()]

    def tools(self):
        """The flat published list in the same order `published_tools` returned it."""
        return list(self._tools)

    def find(self, name):
        """The current definition of one tool by name, or None."""
        return next((tool for tool in self._tools if tool.get("name") == name), None)


class McpGateway:
    """The protocol-facing gateway: native list/call over the existing publication boundary."""

    def __init__(self, service, business_id, identity, production=False, domain=None):
        self.service = service
        self.business_id = business_id
        self.identity = identity
        self.production = production
        self.domain = domain
        self.registry = DomainRegistry(service, business_id, identity, production, only=domain)

    def list_tools(self):
        """Reload and return the native definitions, grouped for the registry but not reordered."""
        modules = self.registry.reload()
        log.info("mcp_gateway_list business_id=%s identity=%s domain=%s native_count=%s meta_count=%s",
                 self.business_id, self.identity, self.domain or "*", len(self.registry.tools()), 0)
        return self.registry.tools()

    def call_tool(self, name, arguments, context=None, idempotency_key=None):
        """Run one native call through the publication and executor path; errors propagate."""
        return self.service.invoke_published(self.business_id, self.identity, name, arguments, context,
                                             idempotency_key, self.production, self.domain, "mcp_stdio")
