"""Reading from the shop: one call helper that retries once, records every attempt, and never hides a failure.


call_read() is for read tools only (a write is never retried: see actions/flow.py). It tries the call, tries once more
when the failure says it may work next time (retryable), and records each attempt in the turn's tool calls. It returns
what happened; the caller decides what to tell the customer.
"""

import time
import uuid
from dataclasses import dataclass
from typing import Any

from agent_service.contracts.errors import UpstreamError
from agent_service.contracts.tools import ToolCallRequest, ToolResult, ToolSpec
from agent_service.domain.decision import Decision, EscalationReason
from agent_service.domain.trace import ToolCallRecord, TraceStep
from agent_service.handoff.redaction import redact
from agent_service.observability import get_langfuse, mask_pii_dict
from agent_service.turn.context import Step, TurnContext

ATTEMPTS = 2  # the call, and one retry in the same turn


@dataclass(frozen=True)
class ReadOutcome:
    """What a read came to. result is the shop's answer (success or error); None when the shop could not be reached."""

    result: ToolResult | None
    error_code: str | None = None

    @property
    def ok(self) -> bool:
        return self.result is not None and self.result.status == "success"

    @property
    def data(self) -> dict[str, Any]:
        return self.result.data if self.result is not None and self.result.status == "success" else {}


def acting_customer(ctx: TurnContext) -> str | None:
    """The customer this conversation verified (identity.ensure_verified), or None. Only code sets it; it travels with
    each tool call so a shop that acts with the customer's own credential can choose it (never a tool argument)."""
    identity = ctx.session.identity
    return identity.customer_id if identity.verified and identity.customer_id else None


def record_retry(ctx: TurnContext, service: str, code: str) -> None:
    """Note in the trace that a dependency failed and was asked once more in the same turn (writes never come here)."""
    ctx.steps.append(TraceStep(stage="retry", status="ok", duration_ms=0.001, detail=f"{service}: {code}, asked again"))


def _record(
    ctx: TurnContext, request: ToolCallRequest, started: float, result: ToolResult | None, code: str | None
) -> None:
    ctx.tool_calls.append(
        ToolCallRecord(
            request_id=request.request_id,
            tool=request.tool,
            operation_kind="read",
            arguments={k: redact(v) if isinstance(v, str) else v for k, v in request.arguments.items()},
            status="success" if result is not None and result.status == "success" else "error",
            error_code=code,
            audit_id=result.audit_id if result is not None else None,
            latency_ms=(time.perf_counter() - started) * 1000,
        )
    )


async def call_read(ctx: TurnContext, tool: str, arguments: dict[str, Any]) -> ReadOutcome:
    """Call a read tool; retry once if the failure is retryable. Never raises for a shop failure."""
    langfuse = get_langfuse()
    span = None
    if langfuse is not None:
        try:
            span = langfuse.span(
                name="shop_tool_call",
                metadata={"tool": tool, "operation": "read"},
                input=mask_pii_dict(arguments),
            )
        except Exception:
            pass

    try:
        capabilities = ctx.deps.capabilities
        if capabilities is None:
            result = ReadOutcome(None, "NO_SHOP")
            if span is not None:
                try:
                    span.end(output={"success": False, "error": "NO_SHOP"})
                except Exception:
                    pass
            return result

        outcome = ReadOutcome(None, "NO_ATTEMPT")
        for attempt in range(ATTEMPTS):
            request = ToolCallRequest(
                request_id=uuid.uuid4().hex,
                tool=tool,
                arguments=arguments,
                idempotency_key=uuid.uuid4().hex,
                acting_customer_id=acting_customer(ctx),
                acting_tenant_id=ctx.tenant.tenant_id,
            )
            started = time.perf_counter()
            retryable = False
            try:
                result = await capabilities.call_tool(ctx.tenant.tenant_id, request)
            except UpstreamError as exc:
                outcome, retryable = ReadOutcome(None, exc.code), exc.retryable
                _record(ctx, request, started, None, exc.code)
            else:
                code = result.error_code if result.status == "error" else None
                _record(ctx, request, started, result, code)
                outcome, retryable = ReadOutcome(result, code), result.retryable
                if result.status == "success":
                    if span is not None:
                        try:
                            span.end(output={"success": True, "attempts": attempt + 1})
                        except Exception:
                            pass
                    return outcome
            ctx.errors.append(f"{tool} failed: {outcome.error_code}")
            if outcome.error_code == "TOOL_NOT_PUBLISHED" and ctx.deps.registry is not None:
                ctx.deps.registry.drop(ctx.tenant.tenant_id)  # the remembered tool list is out of date
            if not retryable:
                break

        if span is not None:
            try:
                span.end(output={"success": False, "error": outcome.error_code, "attempts": ATTEMPTS})
            except Exception:
                pass
        return outcome
    except Exception as exc:
        if span is not None:
            try:
                span.end(level="ERROR", status_message=str(exc))
            except Exception:
                pass
        raise


def output_complete(tool: ToolSpec | None, data: dict[str, Any]) -> bool:
    """Does the answer carry every field the tool promises? An answer with fields missing is not trusted."""
    required = tool.output_schema.get("required", ()) if tool is not None else ()
    return all(field in data for field in required)


PERMANENT_FAILURES = ("IDENTITY_NOT_MAPPED", "IDENTITY_REQUIRED", "TOOLS_REJECTED")


def failed_read(ctx: TurnContext, what: str) -> Step:
    """A read failed even after the retry: say so honestly (never guess), count it, hand off at the limit."""
    session = ctx.session
    session.tool_failures += 1
    # A setup problem (no identity for this customer, or the tools service refused before sending anything) will not
    # go away by asking again: a person looks at it at once instead of the customer retrying in vain.
    permanent = any(e.endswith(PERMANENT_FAILURES) for e in ctx.errors)
    if permanent or session.tool_failures >= ctx.tenant.escalation.max_tool_failures:
        return Step(
            Decision.HANDOFF,
            reason=f"{what} failed {session.tool_failures} times",
            reply_key="handoff_repeated_tool_failure",
            escalation=EscalationReason.REPEATED_TOOL_FAILURE,
            awaiting="human",
        )
    return Step(Decision.CLARIFY, reason=f"{what} failed; told the customer honestly", reply_key="lookup_failed")
