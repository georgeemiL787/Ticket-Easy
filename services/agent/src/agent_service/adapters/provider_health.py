"""Provider reliability: bounded retries, a shared concurrency cap, a circuit breaker, and a preflight health check.

The first live benchmark run was dominated by `BACKEND_UNAVAILABLE`/`UpstreamError` from the provider: every such
failure made the NLU fall back to the rules, which makes a red-team attempt live-inconclusive rather than evidence
about the model. This module adds the transport-level defenses and the evidence needed to tell "the model refused"
apart from "the provider was not reachable".

Nothing here invents a result: a circuit that is open raises `CIRCUIT_OPEN` (treated like any other model failure by
the callers), and the preflight check reports exactly what the provider answered.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, TypeVar

import httpx

from agent_service.contracts.errors import UpstreamError

SERVICE = "llm"
RETRYABLE_CODES = frozenset({"BACKEND_UNAVAILABLE", "TIMEOUT", "RATE_BUDGET", "CIRCUIT_OPEN"})
T = TypeVar("T")
PERMANENT_CODES = frozenset({"UNAUTHORIZED", "MODEL_NOT_FOUND", "BAD_REQUEST"})


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential backoff with jitter for transport/5xx failures (never for auth or a missing model)."""

    max_attempts: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 8.0
    jitter: float = 0.25

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_delay_s < 0 or self.max_delay_s < 0:
            raise ValueError("delays must not be negative")

    def delay(self, attempt: int, *, rng: random.Random | None = None) -> float:
        """Seconds before retry number `attempt` (1 = the first retry)."""
        raw = min(self.max_delay_s, self.base_delay_s * (2 ** max(0, attempt - 1)))
        if self.jitter <= 0:
            return raw
        chooser = rng or random
        return max(0.0, raw * (1.0 + chooser.uniform(-self.jitter, self.jitter)))


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """Stops hammering one (provider, model) after repeated retryable failures; probes it again after `reset_s`."""

    def __init__(
        self,
        *,
        failures_before_open: int = 5,
        reset_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failures_before_open = max(0, failures_before_open)
        self.reset_s = reset_s
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def enabled(self) -> bool:
        return self.failures_before_open > 0

    @property
    def state(self) -> CircuitState:
        if self._opened_at is None:
            return CircuitState.CLOSED
        return CircuitState.HALF_OPEN if self._clock() >= self._opened_at + self.reset_s else CircuitState.OPEN

    def allow(self) -> bool:
        return not self.enabled or self.state is not CircuitState.OPEN

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self, code: str = "") -> None:
        if not self.enabled:
            return
        if self.state is CircuitState.HALF_OPEN:  # the probe failed: stay open for another window
            self._opened_at = self._clock()
            self._failures = self.failures_before_open
            return
        self._failures += 1
        if self._failures >= self.failures_before_open:
            self._opened_at = self._clock()

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "failures": self._failures,
            "failures_before_open": self.failures_before_open,
            "reset_s": self.reset_s,
        }


class BreakerRegistry:
    """One breaker per (provider, model), shared by every job that uses that model."""

    def __init__(self, *, failures_before_open: int = 5, reset_s: float = 30.0) -> None:
        self._failures = failures_before_open
        self._reset_s = reset_s
        self._items: dict[tuple[str, str], CircuitBreaker] = {}

    def get(self, base_url: str, model: str) -> CircuitBreaker | None:
        if self._failures <= 0:
            return None
        key = (base_url.rstrip("/"), model)
        if key not in self._items:
            self._items[key] = CircuitBreaker(failures_before_open=self._failures, reset_s=self._reset_s)
        return self._items[key]

    def snapshots(self) -> dict[str, dict[str, Any]]:
        return {f"{host}|{model}": b.snapshot() for (host, model), b in self._items.items()}


class SemaphoreRegistry:
    """One concurrency cap per provider host (keys rotate, so the host is the shared resource)."""

    def __init__(self, limit: int) -> None:
        self.limit = max(1, limit)
        self._items: dict[str, asyncio.Semaphore] = {}
        self._effective: dict[str, int] = {}

    def get(self, base_url: str) -> asyncio.Semaphore | None:
        if self.limit <= 1:
            return None
        host = base_url.rstrip("/")
        if host not in self._items:
            self._items[host] = asyncio.Semaphore(self.limit)
            self._effective[host] = self.limit
        return self._items[host]

    def retune(self, base_url: str, eligible: int) -> None:
        """The in-flight cap follows the keys that are actually usable: at most one slot per eligible key, and
        never above the operator's configured maximum. A new semaphore replaces the old one (calls already in
        flight keep their old slot, so the cap may be crossed for the seconds those calls need)."""
        if self.limit <= 1:
            return
        host = base_url.rstrip("/")
        effective = min(self.limit, max(1, eligible))
        if host in self._items and effective == self._effective.get(host):
            return  # nothing changed: in-flight calls keep their slot
        if host in self._items:
            self._items[host] = asyncio.Semaphore(effective)
            self._effective[host] = effective


@dataclass(frozen=True)
class ProviderHealth:
    """What a preflight check observed. Never contains a key or a prompt."""

    ok: bool
    base_url: str
    model: str | None
    status_code: int | None
    error_code: str | None
    latency_ms: int
    model_listed: bool | None = None
    detail: str = ""
    keys_tried: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "base_url": self.base_url,
            "model": self.model,
            "status_code": self.status_code,
            "error_code": self.error_code,
            "latency_ms": self.latency_ms,
            "model_listed": self.model_listed,
            "detail": self.detail,
            "keys_tried": self.keys_tried,
        }


def _keys(api_key: str | None) -> list[str]:
    return [k.strip() for k in (api_key or "").split(",") if k.strip()]


def _error_code_of(response: httpx.Response) -> str | None:
    """The provider's own machine code from an error body (e.g. organization_restricted), if it gives one."""
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            return error["code"]
        if isinstance(payload.get("code"), str):
            return payload["code"]
    return None


async def _probe(
    *, base_url: str, key: str | None, model: str | None, timeout_s: float, transport: httpx.AsyncBaseTransport | None
) -> ProviderHealth:
    """One GET /models with one key: the whole reading of a provider, for a single credential."""
    url = base_url.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_s, transport=transport) as client:
            response = await client.get(url, headers=headers)
    except httpx.TimeoutException:
        return ProviderHealth(
            ok=False,
            base_url=base_url,
            model=model,
            status_code=None,
            error_code="TIMEOUT",
            latency_ms=round((time.perf_counter() - started) * 1000),
            detail="the provider did not answer in time",
        )
    except httpx.TransportError as exc:
        return ProviderHealth(
            ok=False,
            base_url=base_url,
            model=model,
            status_code=None,
            error_code="BACKEND_UNAVAILABLE",
            latency_ms=round((time.perf_counter() - started) * 1000),
            detail=f"cannot reach the provider ({type(exc).__name__})",
        )
    latency = round((time.perf_counter() - started) * 1000)
    if response.status_code in (401, 403):
        return ProviderHealth(
            ok=False,
            base_url=base_url,
            model=model,
            status_code=response.status_code,
            error_code="UNAUTHORIZED",
            latency_ms=latency,
            detail="the provider refused the credentials",
        )
    if response.status_code == 404:
        # Some OpenAI-compatible servers do not expose /models; the chat endpoint can still work.
        return ProviderHealth(
            ok=True,
            base_url=base_url,
            model=model,
            status_code=404,
            error_code="MODELS_ENDPOINT_MISSING",
            latency_ms=latency,
            model_listed=None,
            detail="the provider has no /models endpoint (not fatal)",
        )
    if response.status_code == 429 or response.status_code >= 500:
        return ProviderHealth(
            ok=False,
            base_url=base_url,
            model=model,
            status_code=response.status_code,
            error_code="RATE_LIMITED" if response.status_code == 429 else "BACKEND_UNAVAILABLE",
            latency_ms=latency,
            detail=f"the provider answered HTTP {response.status_code}",
        )
    if response.status_code >= 400:
        # A restricted organization answers 400 with its own code. It is this KEY that cannot be used, not the
        # provider: a rotation list may still hold a working key, so the caller tries the next one.
        code = _error_code_of(response)
        return ProviderHealth(
            ok=False,
            base_url=base_url,
            model=model,
            status_code=response.status_code,
            error_code="KEY_RESTRICTED" if code == "organization_restricted" else "BAD_REQUEST",
            latency_ms=latency,
            detail=f"the provider answered HTTP {response.status_code}" + (f" ({code})" if code else ""),
        )
    listed: bool | None = None
    if model:
        try:
            payload = response.json()
            ids = {str(item.get("id")) for item in payload.get("data", []) if isinstance(item, dict)}
            if ids:
                listed = model in ids
        except (ValueError, AttributeError, TypeError):
            listed = None
    return ProviderHealth(
        ok=True,
        base_url=base_url,
        model=model,
        status_code=response.status_code,
        error_code=None,
        latency_ms=latency,
        model_listed=listed,
        detail="the provider is reachable" + ("" if listed is not False else f" but does not list {model!r}"),
    )


async def check_provider(
    *,
    base_url: str,
    api_key: str | None,
    model: str | None = None,
    timeout_s: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProviderHealth:
    """Is at least one configured key usable? The provider's model list, tried key by key, in order.

    A rotation list may mix a restricted or revoked key with working ones (a restricted organization answers 400
    with `organization_restricted`). Stopping at the first key would abort a run that can actually talk to the model,
    and continuing without saying the provider failed would hide a real outage. So every key is tried until one is
    healthy; the result says how many were tried and, when none works, why the first one failed. Keys never appear in
    the result.
    """
    keys = _keys(api_key) or [None]
    failures: list[str] = []
    first: ProviderHealth | None = None
    total_ms = 0
    for index, key in enumerate(keys, start=1):
        health = await _probe(base_url=base_url, key=key, model=model, timeout_s=timeout_s, transport=transport)
        total_ms += health.latency_ms
        health = replace(health, keys_tried=index)
        if health.ok:
            detail = health.detail
            if failures:
                detail = f"{detail}; key {index} of {len(keys)} works ({'; '.join(failures)})"
            return replace(health, detail=detail, latency_ms=total_ms)
        first = first or health
        failures.append(f"key {index}: {health.error_code or health.status_code}")
    assert first is not None
    return replace(
        first,
        keys_tried=len(keys),
        latency_ms=total_ms,
        detail=f"no configured key is usable ({'; '.join(failures)})",
    )


async def probe_key_health(
    *,
    base_url: str,
    api_key: str | None,
    model: str | None = None,
    timeout_s: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ProviderHealth]:
    """Every configured key, probed with one cheap GET /models each (never a model prompt).

    Unlike `check_provider` this does not stop at the first healthy key: one reading per key, so the caller can
    narrow the rotation to the keys that are usable and count how many the provider refused (V-16: the budget is
    computed from the keys that are actually usable, not from the keys that are configured). Keys never appear in
    the results.
    """
    keys = _keys(api_key) or [None]
    return [
        replace(
            await _probe(base_url=base_url, key=key, model=model, timeout_s=timeout_s, transport=transport),
            keys_tried=index,
        )
        for index, key in enumerate(keys, start=1)
    ]


@dataclass
class CallStats:
    """Counters that make 'how often did the provider fail' a number instead of an impression."""

    attempts: int = 0
    successes: int = 0
    retryable_failures: int = 0
    permanent_failures: int = 0
    circuit_refusals: int = 0
    by_code: dict[str, int] = field(default_factory=dict)

    def record(self, outcome: str, code: str | None = None) -> None:
        self.attempts += 1
        if outcome == "success":
            self.successes += 1
            return
        if code == "CIRCUIT_OPEN":
            self.circuit_refusals += 1
        elif outcome == "retryable":
            self.retryable_failures += 1
        else:
            self.permanent_failures += 1
        if code:
            self.by_code[code] = self.by_code.get(code, 0) + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempts": self.attempts,
            "successes": self.successes,
            "retryable_failures": self.retryable_failures,
            "permanent_failures": self.permanent_failures,
            "circuit_refusals": self.circuit_refusals,
            "by_code": dict(sorted(self.by_code.items())),
        }


async def with_retries(
    call: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    breaker: CircuitBreaker | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    stats: CallStats | None = None,
) -> T:
    """Run `call` with bounded retries. Only retryable UpstreamError codes are tried again."""
    if breaker is not None and not breaker.allow():
        if stats is not None:
            stats.record("permanent", "CIRCUIT_OPEN")
        raise UpstreamError(SERVICE, "CIRCUIT_OPEN", "the AI model is stopped after repeated failures", retryable=True)
    last: UpstreamError | None = None
    for attempt in range(1, policy.max_attempts + 1):
        try:
            result = await call()
        except UpstreamError as exc:
            last = exc
            retryable = exc.code in RETRYABLE_CODES or exc.retryable
            if stats is not None:
                stats.record("retryable" if retryable else "permanent", exc.code)
            if breaker is not None and retryable:
                breaker.record_failure(exc.code)
            if retryable and attempt < policy.max_attempts:
                await sleep(policy.delay(attempt))
                continue
            raise
        if breaker is not None:
            breaker.record_success()
        if stats is not None:
            stats.record("success")
        return result
    assert last is not None
    raise last
