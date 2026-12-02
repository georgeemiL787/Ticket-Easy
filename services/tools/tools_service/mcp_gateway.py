"""In-process MCP gateway: one process, one identity, the published tools grouped by domain.

The gateway replaces the handler bodies that used to live in `mcp_server.py`. It holds no
credentials, no executor and no authority of its own: every list and every call goes back through
`Service.published_tools` / `Service.invoke_published`, which re-check the publication, the
identity and the enforcement configuration on each request. A domain is a discovery label, never
an authorization boundary.

Code Mode is the optional, read-only meta-tool surface. `search_tools` and `describe_tool` only
read the same published list; `invoke_tool` routes a read through `invoke_published` with the
`mcp_code_mode` audit channel and refuses a tool unless its artifact is conservatively read-only.
"""
import logging
import re
from dataclasses import dataclass

from . import domains, publishing
from .config import AppError

log = logging.getLogger("tools_service.mcp_gateway")

FALLBACK_DOMAIN = "general"
META_TOOLS = ("search_tools", "describe_tool", "invoke_tool")
META_LIMIT = 25
DEFAULT_LIMIT = 10
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
NO_MATCH_HINT = "No published tool matched those words. Try a tool name, a domain, or fewer words."

META_DEFINITIONS = (
    dict(
        name="search_tools",
        title="Search published tools",
        description="Find published tools by name, title, description, or domain. Read-only: returns tool summaries, never executes one.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "maxLength": 200, "default": ""},
                "domain": {"type": "string", "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": META_LIMIT, "default": DEFAULT_LIMIT},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
        annotations=dict(read_only_hint=True),
    ),
    dict(
        name="describe_tool",
        title="Describe a published tool",
        description="Return the input schema, output schema, annotations, and publication metadata of one published tool. Read-only.",
        input_schema={
            "type": "object",
            "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 128}},
            "required": ["name"],
            "additionalProperties": False,
        },
        annotations=dict(read_only_hint=True),
    ),
    dict(
        name="invoke_tool",
        title="Invoke a published read tool",
        description="Run one published read tool through the same publication and executor checks as a native call. Write tools are refused. Read-only.",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 128},
                "arguments": {"type": "object", "default": {}},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        annotations=dict(read_only_hint=True),
    ),
)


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


def tool_domains(tool):
    """Every domain one published tool belongs to; the primary is first for fresh definitions."""
    meta = wire_meta(tool)
    return tuple(meta.get("domains") or [meta.get("domain") or FALLBACK_DOMAIN])


def read_only_tool(tool):
    """The wire hint, for summaries only. `invoke_tool` never trusts it on its own."""
    return (tool.get("annotations") or {}).get("read_only_hint") is True


def _tokens(value):
    return [token for token in re.split(r"[^a-z0-9]+", (value or "").lower()) if token]


def meta_envelope(tool, output=None, status="succeeded", error=None, message=None):
    """The same result shape native calls use, with no execution row for a read-only meta-tool."""
    return dict(status=status, output=output if status == "succeeded" else None, error=error,
                message=message, execution_id=None, writes=[], tool=tool, publication_id=None,
                artifact=None, environment=None, production_ready=False)


def _rejected(tool, code, message, category, envelope_message=None):
    return meta_envelope(tool, status="rejected",
                         error=dict(code=code, category=category, message=message),
                         message=envelope_message if envelope_message is not None else message)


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

    def search(self, query, domain=None, limit=DEFAULT_LIMIT, offset=0):
        """Rank the published tools for `query`, and page them without ever executing one."""
        tools = self.tools()
        wanted = domains.slug(domain) if domain else None
        if wanted:
            tools = [tool for tool in tools if wanted in tool_domains(tool)]
        query = query.strip()
        if query:
            query_lower = query.lower()
            query_tokens = set(_tokens(query))
            ranked = []
            for tool in tools:
                name = tool.get("name") or ""
                meta = wire_meta(tool)
                name_tokens = set(_tokens(name))
                title_tokens = set(_tokens(tool.get("title")))
                domain_tokens = set(_tokens(meta.get("domain"))) | set(_tokens(meta.get("domain_label")))
                description_tokens = set(_tokens(tool.get("description")))
                score = 100 if name.lower() == query_lower else 60 if name.lower().startswith(query_lower) else 0
                matched = score > 0
                for token in query_tokens:
                    if token in name_tokens:
                        score += 15
                        matched = True
                    if token in title_tokens:
                        score += 8
                        matched = True
                    if token in domain_tokens:
                        score += 5
                        matched = True
                    if token in description_tokens:
                        score += 2
                        matched = True
                if not matched:
                    continue
                if read_only_tool(tool):
                    score += 1
                ranked.append((score, tool))
            ranked.sort(key=lambda pair: (-pair[0], pair[1].get("name") or ""))
        else:
            ranked = [(0, tool) for tool in sorted(
                tools, key=lambda item: (wire_meta(item).get("domain") or FALLBACK_DOMAIN, item.get("name") or ""))]

        total = len(ranked)
        page = ranked[offset:offset + limit]
        truncated = offset + limit < total
        found = dict(
            tools=[dict(name=tool.get("name"), title=tool.get("title"),
                        domain=wire_meta(tool).get("domain") or FALLBACK_DOMAIN,
                        kind="read" if read_only_tool(tool) else "write",
                        description=tool.get("description"), score=score)
                   for score, tool in page],
            total=total,
            truncated=truncated,
        )
        if truncated:
            found["next_offset"] = offset + limit
        if query and total == 0:
            found["hint"] = NO_MATCH_HINT
        return found


class McpGateway:
    """The protocol-facing gateway: native list/call plus optional read-only Code Mode meta-tools."""

    def __init__(self, service, business_id, identity, production=False, domain=None, code_mode=False):
        self.service = service
        self.business_id = business_id
        self.identity = identity
        self.production = production
        self.domain = domain
        self.code_mode = code_mode
        self.registry = DomainRegistry(service, business_id, identity, production, only=domain)

    def list_tools(self):
        """Reload and return the native definitions, then the three meta-tools when Code Mode is on."""
        self.registry.reload()
        native = self.registry.tools()
        meta = [dict(tool) for tool in META_DEFINITIONS] if self.code_mode else []
        log.info("mcp_gateway_list business_id=%s identity=%s domain=%s native_count=%s meta_count=%s",
                 self.business_id, self.identity, self.domain or "*", len(native), len(meta))
        return native + meta

    def call_tool(self, name, arguments, context=None, idempotency_key=None):
        """Handle a meta-tool, or run one native call through the publication and executor path."""
        if name in META_TOOLS:
            if not self.code_mode:
                raise AppError("tool_not_published", "No published tool with this name is available to this server", 404)
            return self._meta_call(name, arguments, context, idempotency_key)
        return self.service.invoke_published(self.business_id, self.identity, name, arguments, context,
                                             idempotency_key, self.production, self.domain, "mcp_stdio")

    def _meta_call(self, name, arguments, context, idempotency_key):
        if name == "search_tools":
            return self._search(arguments)
        if name == "describe_tool":
            return self._describe(arguments)
        return self._invoke(arguments, context, idempotency_key)

    def _not_published(self, tool, name):
        if self.domain:
            detail = f"{name} is not published in this process's domain ({self.domain})"
        else:
            detail = f"No published tool with the name {name} is available to this server"
        return _rejected(tool, "tool_not_published", detail, "publication_unavailable", detail)

    def _search(self, arguments):
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _rejected("search_tools", "invalid_arguments", "search_tools arguments must be a JSON object", "invalid_arguments")
        query = arguments.get("query", "")
        if not isinstance(query, str) or len(query) > 200:
            return _rejected("search_tools", "invalid_arguments", "query must be a string of at most 200 characters", "invalid_arguments")
        domain = arguments.get("domain")
        if domain is not None and (not isinstance(domain, str) or len(domain) > 64):
            return _rejected("search_tools", "invalid_arguments", "domain must be a string of at most 64 characters", "invalid_arguments")
        limit = arguments.get("limit", DEFAULT_LIMIT)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= META_LIMIT:
            return _rejected("search_tools", "invalid_arguments", f"limit must be an integer from 1 to {META_LIMIT}", "invalid_arguments")
        offset = arguments.get("offset", 0)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return _rejected("search_tools", "invalid_arguments", "offset must be an integer of at least 0", "invalid_arguments")
        wanted = domains.slug(domain) if domain else None
        if self.domain and wanted and wanted != self.domain:
            return _rejected("search_tools", "invalid_arguments",
                             f"This process is scoped to the {self.domain} domain", "invalid_arguments")
        self.registry.reload()
        found = self.registry.search(query, wanted, limit, offset)
        log.info("mcp_code_mode_search query_length=%s domain=%s result_count=%s truncated=%s",
                 len(query), wanted or self.domain or "*", len(found["tools"]), found["truncated"])
        return meta_envelope("search_tools", output=found)

    def _describe(self, arguments):
        if not isinstance(arguments, dict):
            return _rejected("describe_tool", "invalid_arguments", "describe_tool arguments must be a JSON object", "invalid_arguments")
        name = arguments.get("name")
        if not isinstance(name, str) or not name or len(name) > 128:
            return _rejected("describe_tool", "invalid_arguments", "name must be a non-empty string of at most 128 characters", "invalid_arguments")
        self.registry.reload()
        tool = self.registry.find(name)
        log.info("mcp_code_mode_describe tool=%s found=%s", name, tool is not None)
        if tool is None:
            return self._not_published("describe_tool", name)
        return meta_envelope("describe_tool", output=tool)

    def _invoke(self, arguments, context, idempotency_key):
        if not isinstance(arguments, dict):
            return _rejected("invoke_tool", "invalid_arguments", "invoke_tool arguments must be a JSON object", "invalid_arguments")
        name = arguments.get("name")
        if not isinstance(name, str) or not name or len(name) > 128:
            return _rejected("invoke_tool", "invalid_arguments", "name must be a non-empty string of at most 128 characters", "invalid_arguments")
        call_arguments = arguments.get("arguments", {})
        if not isinstance(call_arguments, dict):
            return _rejected("invoke_tool", "invalid_arguments", "arguments must be a JSON object", "invalid_arguments")
        self.registry.reload()
        tool = self.registry.find(name)
        if tool is None:
            return self._not_published("invoke_tool", name)
        if not self._is_read_only(tool):
            log.info("mcp_code_mode_refused tool=%s code=code_mode_read_only", name)
            return _rejected("invoke_tool", "code_mode_read_only", "invoke_tool runs read tools only; no request was sent",
                             "permission_denied", "This tool changes data; use a native call or the agent's action gates.")
        try:
            envelope = self.service.invoke_published(self.business_id, self.identity, name, call_arguments, context,
                                                     idempotency_key, self.production, self.domain, "mcp_code_mode")
        except AppError as exc:
            log.info("mcp_code_mode_refused tool=%s code=%s", name, exc.code)
            if exc.code == "tool_not_published":
                return self._not_published("invoke_tool", name)
            return _rejected("invoke_tool", exc.code, exc.message,
                             publishing.REJECTED_CATEGORIES.get(exc.code, "configuration_error"),
                             exc.message + " No request was sent.")
        log.info("mcp_code_mode_invoke tool=%s read_only=true status=%s execution_id=%s",
                 name, envelope["status"], envelope.get("execution_id"))
        return envelope

    def _is_read_only(self, tool):
        """Fail closed unless the published artifact has only read steps and the derived hint agrees."""
        if not read_only_tool(tool):
            return False
        meta = wire_meta(tool)
        artifact_id = meta.get("artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id:
            return False
        try:
            artifact = self.service.artifact(artifact_id)
        except Exception:
            return False
        if not isinstance(artifact, dict):
            return False
        if meta.get("artifact_sha256") and artifact.get("sha256") != meta["artifact_sha256"]:
            return False
        steps = (artifact.get("content") or {}).get("steps")
        if not isinstance(steps, list) or not steps:
            return False
        return all(isinstance(step, dict) and str(step.get("method") or "").upper() in SAFE_METHODS
                   and step.get("effect") == "read" for step in steps)
