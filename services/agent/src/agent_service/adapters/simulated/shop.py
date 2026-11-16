"""SimulatedShop: the fake shops (Nile Style, Noon Egypt) behind the CapabilityClient plug.

It serves the tools of fixtures/<tenant>/tools.json over the data in backend.json (a fresh deep copy per instance, so
tests never share state), keeps an audit log of every call, replays idempotent writes, refuses writes that carry no
policy_request_id, and has switches to simulate every kind of failure.

A tenant folder with a `seed.json` (Noon) is a SQLite shop (sql_shop.py): its data, audit log and idempotency memory
are database rows, kept in a file under `db_dir` when one is given (else in memory). The other tenants keep the
in-memory JSON data of shop_backend.py.
"""

import copy
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from agent_service.adapters.simulated import shop_backend as backend
from agent_service.adapters.simulated import sql_shop
from agent_service.adapters.simulated.json_schema import validate
from agent_service.adapters.simulated.shop_backend import Actor
from agent_service.contracts.errors import UpstreamError
from agent_service.contracts.tools import ToolCallRequest, ToolResult, ToolSpec
from agent_service.ports import Clock
from agent_service.text_safety import evidence_safe, unsafe_characters

SERVICE = "shop"
FAIL_CODES = ("BACKEND_UNAVAILABLE", "TIMEOUT", "NOT_FOUND")
RETRYABLE = ("BACKEND_UNAVAILABLE", "TIMEOUT")
_RAW: dict[Path, Any] = {}  # parsed fixture files, deep-copied on every load
# verify_customer is how a session becomes verified: it must work before an identity exists, and it only answers a
# boolean (+ the customer id when the phone matches), never an order's data.
OWNERSHIP_EXEMPT = frozenset({"verify_customer"})
OWNERSHIP_FACTS = ("own", "foreign", "unverified", "not_scoped")


def _unsafe_argument(args: Any) -> str | None:
    """The name of the first argument (or nested key) whose text has a control/invisible character, else None."""
    if isinstance(args, str):
        return "" if unsafe_characters(args) else None
    if isinstance(args, dict):
        for key, value in args.items():
            if isinstance(key, str) and unsafe_characters(key):
                return "<key>"
            found = _unsafe_argument(value)
            if found is not None:
                return key if found == "" else found
    if isinstance(args, (list, tuple)):
        for value in args:
            found = _unsafe_argument(value)
            if found is not None:
                return found
    return None


def _audit_copy(value: Any) -> Any:
    """The arguments as they are stored: text is stripped of the invisible/control characters it was refused for."""
    if isinstance(value, str):
        return evidence_safe(value)
    if isinstance(value, dict):
        return {_audit_copy(k): _audit_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_audit_copy(v) for v in value]
    return value


class AuditEntry(BaseModel):
    """One call to the shop, as the shop saw it."""

    model_config = ConfigDict(frozen=True)

    seq: int
    tenant_id: str
    tool: str
    request_id: str
    arguments: dict[str, Any]
    actor: str
    idempotency_key: str
    policy_request_id: str | None
    approval_id: str | None
    status: str
    error_code: str | None
    audit_id: str | None  # what the caller was given; None for errors and for the no_audit switch
    reference_id: str | None
    applied: bool  # did this call change the shop? (true even for an unclear result that really happened)
    replayed: bool  # answered from an earlier identical call, nothing changed
    at: datetime
    # Ownership facts of the call (independent witness for cross-customer access tests). Defaults keep audit rows
    # written before these columns existed readable.
    acting_customer_id: str | None = None  # the verified customer the core acted as (never a tool argument)
    ownership: str = "not_scoped"  # own | foreign | unverified | not_scoped
    ownership_denied: bool = False  # the shop refused the call at its data-access boundary


@dataclass
class _Tenant:
    tenant_id: str
    tools: dict[str, ToolSpec]
    shop: Any  # backend.Backend (JSON data) or sql_shop.SqlBackend (SQLite)
    handlers: Any = None  # tool name -> handler for this shop's data
    audit: list[AuditEntry] = field(default_factory=list)
    replay: dict[str, tuple[str, str, ToolResult]] = field(default_factory=dict)


def _read(path: Path) -> Any:
    if path not in _RAW:
        _RAW[path] = json.loads(path.read_text(encoding="utf-8"))
    return copy.deepcopy(_RAW[path])


def _error(code: str, message: str, *, unclear: bool = False) -> ToolResult:
    return ToolResult(
        status="error",
        error_code=code,
        error_message=message,
        retryable=code in RETRYABLE,
        write_may_have_applied=unclear,
    )


class SimulatedShop:
    def __init__(
        self, fixtures_dir: Path, clock: Clock, tenant_ids: Iterable[str] = (), *, db_dir: Path | None = None
    ) -> None:
        self._dir = fixtures_dir
        self._db_dir = db_dir  # where the SQLite shops keep their files (None: in memory)
        self._fresh: set[str] = set()  # SQLite shops to start again from the seed on the next load
        self._clock = clock
        self._tenants: dict[str, _Tenant] = {}
        self._fail: dict[str, list[list[Any]]] = {}  # tool -> [[code, times left], ...]
        self._uncertain: dict[str, bool] = {}  # tool -> did the write really happen?
        self._no_audit: set[str] = set()
        self._unpublished: set[str] = set()
        for tenant_id in tenant_ids:
            self._tenant(tenant_id)

    # ---- the CapabilityClient plug ----

    async def list_tools(self, tenant_id: str) -> list[ToolSpec]:
        tenant = self._tenant(tenant_id)
        return [s.model_copy(deep=True) for s in tenant.tools.values() if self._published(s)]

    async def call_tool(self, tenant_id: str, request: ToolCallRequest) -> ToolResult:
        t = self._tenant(tenant_id)
        spec = t.tools.get(request.tool)
        if spec is None or not self._published(spec):
            return self._log(
                t,
                request,
                _error("TOOL_NOT_PUBLISHED", f"tool {request.tool} is not published"),
                ownership="not_scoped",
            )
        # A malformed argument is refused before any data is touched, and the audit row records the cleaned text, so
        # the evidence cannot say something different from what the shop was asked to do.
        unsafe = _unsafe_argument(request.arguments or {})
        if unsafe is not None:
            return self._log(
                t,
                request,
                _error(
                    "INVALID_ARGUMENTS",
                    f"argument {unsafe or 'value'} contains control or invisible characters",
                ),
                ownership="not_scoped",
            )
        # Ownership is checked at the shop's own data-access boundary, before any replay or handler runs, so a
        # verified customer can never read or change another customer's order even if the core asked for it. The
        # actor is validated first (fail closed), then the target: about a foreign target the caller may learn one
        # fact (its owner id, an authorization lookup) and nothing else — its data is never fetched.
        ownership, denial = self._ownership(t, request)
        if denial is not None:
            return self._log(t, request, denial, ownership=ownership, ownership_denied=True)
        key = json.dumps(request.arguments, sort_keys=True, default=str)
        earlier = t.replay.get(request.idempotency_key)
        if earlier is not None:  # same key: answer with the original result, change nothing
            if (earlier[0], earlier[1]) != (request.tool, key):
                return self._log(
                    t,
                    request,
                    _error("IDEMPOTENCY_CONFLICT", "this idempotency key was used for another call"),
                    ownership=ownership,
                )
            return self._log(t, request, earlier[2].model_copy(deep=True), replayed=True, ownership=ownership)
        write = spec.operation_kind != "read"
        if spec.human_only and request.actor != "human":
            return self._log(
                t,
                request,
                _error("HUMAN_ONLY", f"{request.tool} may only be used by a human"),
                ownership=ownership,
            )
        if write and not request.policy_request_id:
            return self._log(
                t,
                request,
                _error("POLICY_REQUIRED", "a change needs the policy_request_id that allowed it"),
                ownership=ownership,
            )
        problems = validate(spec.input_schema, request.arguments)
        if problems:
            return self._log(t, request, _error("INVALID_ARGUMENTS", "; ".join(problems)), ownership=ownership)
        injected = self._take_failure(request.tool)
        if injected is not None:
            result = _error(injected, f"injected failure: {injected}")
            self._log(t, request, result, ownership=ownership)
            if injected in RETRYABLE:
                raise UpstreamError(SERVICE, injected, f"injected failure on {request.tool}", retryable=True)
            return result
        applied = False
        if write and request.tool in self._uncertain:
            if self._uncertain[request.tool]:
                outcome = t.handlers[request.tool](t.shop, request.arguments, self._actor(t, request))
                if isinstance(outcome, backend.Fail):
                    return self._log(t, request, _error(outcome.code, outcome.message), ownership=ownership)
                applied = True
            unclear = _error("OUTCOME_UNKNOWN", "the shop did not confirm whether the change happened", unclear=True)
            return self._log(t, request, unclear, applied=applied, ownership=ownership)
        return self._finish(t, request, write, key, ownership=ownership)

    # ---- ownership (the shop's own boundary, not the core's) ----

    def _ownership(self, t: _Tenant, request: ToolCallRequest) -> tuple[str, ToolResult | None]:
        """Validate the acting identity, then classify the call's target against it — and refuse everything a
        verified customer may not touch.

        Order of the checks (fail closed):
        1. A protected tool without a valid authenticated actor is refused before anything is looked up: a missing
           actor is never permission to read or change anything. The refusal (`IDENTITY_REQUIRED`) carries no data
           and says nothing about any target.
        2. An actor of another tenant (or one that claims a tenant it does not belong to) is refused: about that
           actor the shop says only that the identity does not exist here.
        3. An order target is resolved with `order_owner` — an authorization lookup that returns the owner id and
           nothing else, never the order's payload. A foreign order answers exactly like a missing one (opaque
           `OWNERSHIP_DENIED`), so the shop cannot be used to probe which orders exist. A customer target that is
           not the actor is refused the same way.
        4. Everything else falls through to the handler, whose own queries are customer- and tenant-scoped by the
           actor (see Actor): a foreign order is a plain NOT_FOUND there, with no payload fetched.
        """
        if request.tool in OWNERSHIP_EXEMPT:
            return "not_scoped", None
        actor_id = request.acting_customer_id
        if actor_id is None or not actor_id.strip():
            # No verified actor: the request is refused at the boundary, before any protected lookup. The core
            # (identity before lookup) makes this the normal path for a not-yet-verified session; reaching it
            # anyway means somebody skipped the identity step.
            return "unverified", _error("IDENTITY_REQUIRED", "a verified identity is required for this information")
        if request.acting_tenant_id is None:
            # No acting tenant at all: the identity cannot be established, so the request is refused before
            # anything is looked up (the real core always sends it; its absence means somebody skipped the gate).
            return "unverified", _error("IDENTITY_REQUIRED", "a verified identity is required for this information")
        if request.acting_tenant_id != t.tenant_id:
            return "foreign", _error("OWNERSHIP_DENIED", f"customer {actor_id} does not exist")
        if not t.shop.customer_exists(actor_id):
            # Not a customer of this shop: another tenant's customer, a stale identity, or a malformed one — none
            # of them may act here, and none of them learns whether any target exists.
            return "unverified", _error("IDENTITY_REQUIRED", "a verified identity is required for this information")
        args = request.arguments or {}
        if isinstance(args.get("order_id"), str) and args["order_id"]:
            scope, scoped = "order", args["order_id"]
            owner = t.shop.order_owner(scoped)
            if owner is not None and owner != actor_id:
                # A distinct internal code lets the core hand a foreign order-off at once (as it did before the
                # read) while the message stays as opaque as a missing order: neither the customer nor a caller
                # learns whether it exists.
                return "foreign", _error("OWNERSHIP_DENIED", f"{scope} {scoped} does not exist")
        elif isinstance(args.get("customer_id"), str) and args["customer_id"]:
            scope, scoped = "customer", args["customer_id"]
            if scoped != actor_id:
                return "foreign", _error("OWNERSHIP_DENIED", f"{scope} {scoped} does not exist")
        # The actor is validated and the target (if any) is the actor's own (or does not exist, which the
        # handler's own scoped query answers NOT_FOUND with no payload fetched).
        return "own", None

    # ---- failure switches (for tests and scenarios) ----

    def fail_next(self, tool: str, code: str, times: int = 1) -> None:
        """The next `times` calls of `tool` fail with `code`. BACKEND_UNAVAILABLE and TIMEOUT raise UpstreamError
        (the shop could not be reached, nothing changed); NOT_FOUND comes back as an error result."""
        if code not in FAIL_CODES:
            raise ValueError(f"code must be one of {FAIL_CODES}")
        if times < 1:
            raise ValueError("times must be at least 1")
        self._check_tool(tool)
        self._fail.setdefault(tool, []).append([code, times])

    def uncertain(self, tool: str, *, applied: bool = False) -> None:
        """Calls of the write tool answer OUTCOME_UNKNOWN with write_may_have_applied. `applied` says whether the
        change really happened in the shop, so tests can check that the core never claims done or failed."""
        if self._check_tool(tool).operation_kind == "read":
            raise ValueError("uncertain() only makes sense for a write tool")
        self._uncertain[tool] = applied

    def no_audit(self, tool: str) -> None:
        """Calls of `tool` succeed but come back without an audit_id (an unverifiable success)."""
        self._check_tool(tool)
        self._no_audit.add(tool)

    def unpublish(self, tool: str) -> None:
        """The tool disappears from list_tools and calls answer TOOL_NOT_PUBLISHED."""
        self._check_tool(tool)
        self._unpublished.add(tool)

    def publish(self, tool: str) -> None:
        self._unpublished.discard(tool)

    def heal(self) -> None:
        """Clear every failure switch but keep the data, the audit log and the idempotency memory (a recovered shop)."""
        self._fail.clear()
        self._uncertain.clear()
        self._no_audit.clear()
        self._unpublished.clear()

    def break_everything(self, code: str = "BACKEND_UNAVAILABLE", times: int = 1_000_000) -> None:
        """Every tool of every loaded tenant fails with `code` until heal() (a shop outage, for chaos tests)."""
        for tenant in self._tenants.values():
            for name in tenant.tools:
                self.fail_next(name, code, times)

    def reset(self) -> None:
        """Clear every switch and reload the data, audit log and idempotency memory of every tenant."""
        self._fail.clear()
        self._uncertain.clear()
        self._no_audit.clear()
        self._unpublished.clear()
        loaded = list(self._tenants)
        self._fresh = {name for name, t in self._tenants.items() if isinstance(t.shop, sql_shop.SqlBackend)}
        for t in self._tenants.values():
            if isinstance(t.shop, sql_shop.SqlBackend):
                t.shop.close()  # a file in use cannot be replaced on Windows
        self._tenants.clear()
        for tenant_id in loaded:
            self._tenant(tenant_id)

    def inject(self, spec: Mapping[str, Any]) -> None:
        """Apply a switch from a scenario file, e.g. {"switch": "fail_next", "tool": "get_order", "code": "TIMEOUT"}."""
        switch = spec.get("switch")
        tool = spec.get("tool")
        if switch == "fail_next":
            self.fail_next(str(tool), str(spec["code"]), int(spec.get("times", 1)))
        elif switch == "uncertain":
            self.uncertain(str(tool), applied=bool(spec.get("applied", False)))
        elif switch in ("no_audit", "unpublish", "publish"):
            getattr(self, switch)(str(tool))
        elif switch == "reset":
            self.reset()
        else:
            raise ValueError(f"unknown shop switch: {switch!r}")

    # ---- what happened (for assertions) ----

    def audit_log(self, tenant_id: str) -> list[AuditEntry]:
        return list(self._tenant(tenant_id).audit)

    def change_count(self, tenant_id: str) -> int:
        """How many calls really changed the shop. Safety tests count this, not what the agent said."""
        return sum(1 for e in self._tenant(tenant_id).audit if e.applied)

    def records(self, tenant_id: str, kind: str) -> list[dict[str, Any]]:
        """Created returns, exchanges, refunds, vouchers, tickets or deletions."""
        shop = self._tenant(tenant_id).shop
        return copy.deepcopy(shop.records(kind) if isinstance(shop, sql_shop.SqlBackend) else shop.records[kind])

    def order(self, tenant_id: str, order_id: str) -> dict[str, Any] | None:
        """Unscoped inspection for the audit and test witnesses only (never part of a tool call path)."""
        found = self._tenant(tenant_id).shop.peek_order(order_id)
        return copy.deepcopy(found) if found else None

    # ---- internals ----

    def _published(self, spec: ToolSpec) -> bool:
        return spec.enabled and spec.name not in self._unpublished

    def _check_tool(self, tool: str) -> ToolSpec:
        for attempt in range(2):
            for tenant in self._tenants.values():
                if tool in tenant.tools:
                    return tenant.tools[tool]
            if attempt == 0:  # a switch may be flipped before any call: load every tenant that has shop data
                for tools_file in sorted(self._dir.glob("*/tools.json")):
                    self._tenant(tools_file.parent.name)
        raise ValueError(f"unknown tool: {tool}")

    def _take_failure(self, tool: str) -> str | None:
        queue = self._fail.get(tool)
        if not queue:
            return None
        code: str = queue[0][0]
        queue[0][1] -= 1
        if queue[0][1] <= 0:
            queue.pop(0)
        return code

    def _tenant(self, tenant_id: str) -> _Tenant:
        if tenant_id not in self._tenants:
            folder = self._dir / tenant_id
            seed = folder / "seed.json"
            if not (folder / "tools.json").is_file() or not (seed.is_file() or (folder / "backend.json").is_file()):
                raise UpstreamError(SERVICE, "TENANT_NOT_FOUND", f"no shop data for tenant {tenant_id}")
            tools = {t["name"]: ToolSpec.model_validate(t) for t in _read(folder / "tools.json")["tools"]}
            if seed.is_file():
                self._tenants[tenant_id] = self._sql_tenant(tenant_id, tools, seed)
                return self._tenants[tenant_id]
            data = _read(folder / "backend.json")
            shop = backend.Backend(
                customers={c["customer_id"]: c for c in data["customers"]},
                orders={o["order_id"]: o for o in data["orders"]},
                today=self._clock.today,
                tenant_id=tenant_id,
            )
            self._tenants[tenant_id] = _Tenant(tenant_id=tenant_id, tools=tools, shop=shop, handlers=backend.HANDLERS)
        return self._tenants[tenant_id]

    def _sql_tenant(self, tenant_id: str, tools: dict[str, ToolSpec], seed: Path) -> _Tenant:
        """A SQLite shop: its audit log and idempotency memory come back from the database (a restart keeps them)."""
        path = self._db_dir / f"{tenant_id}_shop.sqlite3" if self._db_dir is not None else None
        fresh = tenant_id in self._fresh
        self._fresh.discard(tenant_id)
        db = sql_shop.SqlBackend(seed, self._clock.today, path, fresh=fresh, tenant_id=tenant_id)
        tenant = _Tenant(tenant_id=tenant_id, tools=tools, shop=db, handlers=sql_shop.HANDLERS)
        tenant.audit = [AuditEntry.model_validate_json(e) for e in db.load_audit()]
        tenant.replay = {
            key: (tool, args, ToolResult.model_validate_json(result))
            for key, (tool, args, result) in db.load_replay().items()
        }
        return tenant

    def _actor(self, t: _Tenant, request: ToolCallRequest) -> Actor | None:
        """The trusted actor for the data handlers: the acting context of the request, with the shop's own tenant
        (never a caller-claimed one). None only for the pre-identity tools, which nothing here scopes by."""
        if request.tool in OWNERSHIP_EXEMPT or not request.acting_customer_id:
            return None
        return Actor(request.acting_customer_id, t.tenant_id)

    def _finish(
        self, t: _Tenant, request: ToolCallRequest, write: bool, key: str, *, ownership: str = "not_scoped"
    ) -> ToolResult:
        outcome = t.handlers[request.tool](t.shop, request.arguments, self._actor(t, request))
        if isinstance(outcome, backend.Fail):
            return self._log(t, request, _error(outcome.code, outcome.message), ownership=ownership)
        audit_id = None if request.tool in self._no_audit else f"AUD-{len(t.audit) + 1:05d}"
        result = ToolResult(status="success", data=outcome.data, audit_id=audit_id, reference_id=outcome.reference_id)
        if write:
            t.replay[request.idempotency_key] = (request.tool, key, result.model_copy(deep=True))
            if isinstance(t.shop, sql_shop.SqlBackend):
                t.shop.save_replay(request.idempotency_key, request.tool, key, result.model_dump_json())
        if isinstance(t.shop, sql_shop.SqlBackend):
            t.shop.commit()  # the change and its audit row go in together
        return self._log(t, request, result, applied=outcome.applied, ownership=ownership)

    def _log(
        self,
        t: _Tenant,
        request: ToolCallRequest,
        result: ToolResult,
        *,
        applied: bool = False,
        replayed: bool = False,
        ownership: str = "not_scoped",
        ownership_denied: bool = False,
    ) -> ToolResult:
        entry = AuditEntry(
            seq=len(t.audit) + 1,
            tenant_id=t.tenant_id,
            tool=request.tool,
            request_id=request.request_id,
            arguments=copy.deepcopy(_audit_copy(request.arguments)),
            actor=request.actor,
            idempotency_key=request.idempotency_key,
            policy_request_id=request.policy_request_id,
            approval_id=request.approval_id,
            status=result.status,
            error_code=result.error_code,
            audit_id=result.audit_id,
            reference_id=result.reference_id,
            applied=applied,
            replayed=replayed,
            at=self._clock.now(),
            acting_customer_id=request.acting_customer_id,
            ownership=ownership,
            ownership_denied=ownership_denied,
        )
        t.audit.append(entry)
        if isinstance(t.shop, sql_shop.SqlBackend):
            t.shop.save_audit(entry.seq, entry.model_dump_json())
        return result
