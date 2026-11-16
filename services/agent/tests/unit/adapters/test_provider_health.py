"""Provider reliability: bounded retries, backoff, concurrency cap, breaker and preflight health check.

The witnesses are the transport call counts and the deliberately injected failures, not what the model "would say".
"""

from __future__ import annotations

import asyncio
import json
import random

import httpx
import pytest

from agent_service.adapters.llm import OpenAICompatibleLLM
from agent_service.adapters.provider_health import (
    BreakerRegistry,
    CallStats,
    CircuitBreaker,
    CircuitState,
    RetryPolicy,
    check_provider,
    with_retries,
)
from agent_service.contracts.errors import UpstreamError


def ok_body() -> dict:
    return {"choices": [{"message": {"content": json.dumps({"intent": "lookup"})}}]}


# ---- retry policy ----


def test_backoff_grows_and_is_bounded() -> None:
    policy = RetryPolicy(max_attempts=4, base_delay_s=0.5, max_delay_s=3.0, jitter=0.0)
    assert [policy.delay(n) for n in (1, 2, 3, 4)] == [0.5, 1.0, 2.0, 3.0]


def test_jitter_stays_within_the_band() -> None:
    policy = RetryPolicy(base_delay_s=1.0, jitter=0.25)
    values = [policy.delay(1, rng=random.Random(seed)) for seed in range(50)]
    assert all(0.75 <= v <= 1.25 for v in values)
    assert len(set(values)) > 1


# ---- circuit breaker ----


def test_breaker_opens_after_repeated_failures_and_probes_again_after_reset() -> None:
    now = [100.0]
    breaker = CircuitBreaker(failures_before_open=2, reset_s=30.0, clock=lambda: now[0])
    assert breaker.allow() and breaker.state is CircuitState.CLOSED
    breaker.record_failure("BACKEND_UNAVAILABLE")
    assert breaker.state is CircuitState.CLOSED
    breaker.record_failure("BACKEND_UNAVAILABLE")
    assert breaker.state is CircuitState.OPEN and not breaker.allow()
    now[0] += 31
    assert breaker.state is CircuitState.HALF_OPEN and breaker.allow()
    breaker.record_failure("TIMEOUT")  # the probe failed: open again
    assert breaker.state is CircuitState.OPEN
    now[0] += 31
    breaker.record_success()
    assert breaker.state is CircuitState.CLOSED and breaker.allow()


def test_a_disabled_breaker_never_opens() -> None:
    breaker = CircuitBreaker(failures_before_open=0)
    for _ in range(100):
        breaker.record_failure("TIMEOUT")
    assert breaker.allow() and breaker.state is CircuitState.CLOSED


def test_breakers_are_shared_per_provider_and_model() -> None:
    registry = BreakerRegistry(failures_before_open=3, reset_s=10)
    one = registry.get("https://api.example/v1/", "m")
    assert one is registry.get("https://api.example/v1", "m")
    assert one is not registry.get("https://api.example/v1", "other")


# ---- retry loop ----


async def test_a_retryable_failure_is_retried_and_then_succeeds() -> None:
    calls = {"n": 0}

    async def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise UpstreamError("llm", "BACKEND_UNAVAILABLE", "x", retryable=True)
        return "done"

    stats = CallStats()
    result = await with_retries(flaky, RetryPolicy(max_attempts=3, base_delay_s=0), sleep=_no_sleep, stats=stats)
    assert result == "done" and calls["n"] == 3
    assert stats.retryable_failures == 2 and stats.successes == 1


async def test_a_permanent_failure_is_not_retried() -> None:
    calls = {"n": 0}

    async def denied() -> str:
        calls["n"] += 1
        raise UpstreamError("llm", "UNAUTHORIZED", "no")

    with pytest.raises(UpstreamError):
        await with_retries(denied, RetryPolicy(max_attempts=4), sleep=_no_sleep)
    assert calls["n"] == 1


async def test_retries_stop_at_the_cap_and_the_last_error_is_raised() -> None:
    calls = {"n": 0}

    async def down() -> str:
        calls["n"] += 1
        raise UpstreamError("llm", "TIMEOUT", "slow", retryable=True)

    with pytest.raises(UpstreamError) as raised:
        await with_retries(down, RetryPolicy(max_attempts=3, base_delay_s=0), sleep=_no_sleep)
    assert calls["n"] == 3 and raised.value.code == "TIMEOUT"


async def test_an_open_circuit_refuses_without_calling_the_provider() -> None:
    breaker = CircuitBreaker(failures_before_open=1)
    breaker.record_failure("BACKEND_UNAVAILABLE")
    called = False

    async def call() -> str:
        nonlocal called
        called = True
        return "x"

    with pytest.raises(UpstreamError) as raised:
        await with_retries(call, RetryPolicy(max_attempts=3), breaker=breaker, sleep=_no_sleep)
    assert raised.value.code == "CIRCUIT_OPEN" and called is False


# ---- the HTTP client uses them ----


def _client(handler, **options) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        base_url="https://api.example/v1",
        model="m",
        api_key="secret-key",
        transport=httpx.MockTransport(handler),
        **options,
    )


async def test_the_client_retries_a_500_and_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(500, text="upstream down")
        return httpx.Response(200, json=ok_body())

    stats = CallStats()
    client = _client(handler, retry=RetryPolicy(max_attempts=3, base_delay_s=0), stats=stats, sleep=_no_sleep)
    result = await client.complete_json(system="s", user="u", schema_hint={"type": "object"})
    assert result == {"intent": "lookup"}
    assert calls["n"] == 3 and stats.attempts == 3 and stats.successes == 1


async def test_the_client_does_not_retry_a_bad_key() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, text="no")

    client = _client(handler, retry=RetryPolicy(max_attempts=4, base_delay_s=0), sleep=_no_sleep)
    with pytest.raises(UpstreamError) as raised:
        await client.complete_json(system="s", user="u", schema_hint={})
    assert raised.value.code == "UNAUTHORIZED" and calls["n"] == 1


async def test_the_concurrency_cap_bounds_requests_in_flight() -> None:
    in_flight = {"now": 0, "max": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        in_flight["now"] += 1
        in_flight["max"] = max(in_flight["max"], in_flight["now"])
        await asyncio.sleep(0.01)
        in_flight["now"] -= 1
        return httpx.Response(200, json=ok_body())

    client = OpenAICompatibleLLM(
        base_url="https://api.example/v1", model="m", api_key="k",
        transport=httpx.MockTransport(handler), concurrency=asyncio.Semaphore(2),
        retry=RetryPolicy(max_attempts=1),
    )  # fmt: skip
    await asyncio.gather(*(client.complete_json(system="s", user=f"u{i}", schema_hint={}) for i in range(8)))
    assert in_flight["max"] <= 2


async def _no_sleep(_: float) -> None:
    return None


# ---- preflight health ----


async def test_health_check_reports_a_reachable_provider_and_the_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/models")
        assert request.headers["authorization"] == "Bearer secret-key"
        return httpx.Response(200, json={"data": [{"id": "m"}, {"id": "other"}]})

    health = await check_provider(
        base_url="https://api.example/v1",
        api_key="secret-key",
        model="m",
        transport=httpx.MockTransport(handler),
    )
    assert health.ok and health.model_listed is True and health.status_code == 200
    assert "secret-key" not in json.dumps(health.as_dict())


async def test_health_check_says_when_the_model_is_not_listed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "other"}]})

    health = await check_provider(
        base_url="https://api.example/v1", api_key="k", model="m", transport=httpx.MockTransport(handler)
    )
    assert health.ok and health.model_listed is False


@pytest.mark.parametrize(
    ("status", "error_code", "ok"),
    [(401, "UNAUTHORIZED", False), (429, "RATE_LIMITED", False), (500, "BACKEND_UNAVAILABLE", False)],
)
async def test_health_check_maps_provider_statuses(status: int, error_code: str, ok: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="x")

    health = await check_provider(
        base_url="https://api.example/v1", api_key="k", model="m", transport=httpx.MockTransport(handler)
    )
    assert (health.ok, health.error_code) == (ok, error_code)


async def test_a_provider_without_a_models_endpoint_is_not_called_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    health = await check_provider(
        base_url="https://api.example/v1", api_key="k", model="m", transport=httpx.MockTransport(handler)
    )
    assert health.ok and health.error_code == "MODELS_ENDPOINT_MISSING"


async def test_a_timeout_is_reported_as_a_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("slow", request=request)

    health = await check_provider(
        base_url="https://api.example/v1", api_key="k", model="m", transport=httpx.MockTransport(handler)
    )
    assert not health.ok and health.error_code == "TIMEOUT"


async def test_a_restricted_organization_is_this_keys_problem_not_the_providers() -> None:
    """A restricted org answers 400 with its own code: the next key in a rotation list may be fine."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "restricted", "code": "organization_restricted"}})

    health = await check_provider(
        base_url="https://api.example/v1", api_key="k1", model="m", transport=httpx.MockTransport(handler)
    )
    assert not health.ok and health.error_code == "KEY_RESTRICTED" and health.keys_tried == 1


async def test_the_preflight_uses_a_working_key_after_a_restricted_one() -> None:
    """The witness is the request headers: key 1 was tried (and refused), key 2 was tried and answered."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(key)
        if key == "restricted-key":
            return httpx.Response(400, json={"error": {"code": "organization_restricted"}})
        return httpx.Response(200, json={"data": [{"id": "m"}]})

    health = await check_provider(
        base_url="https://api.example/v1",
        api_key="restricted-key,good-key",
        model="m",
        transport=httpx.MockTransport(handler),
    )
    assert seen == ["restricted-key", "good-key"]
    assert health.ok and health.model_listed is True and health.keys_tried == 2
    assert "key 2 of 2 works (key 1: KEY_RESTRICTED)" in health.detail
    assert "restricted-key" not in json.dumps(health.as_dict())  # a key never reaches a report


async def test_every_key_failing_says_so_and_names_the_first_reason() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="nope")

    health = await check_provider(
        base_url="https://api.example/v1",
        api_key="k1,k2,k3",
        model="m",
        transport=httpx.MockTransport(handler),
    )
    assert not health.ok and health.error_code == "UNAUTHORIZED" and health.keys_tried == 3
    assert (
        health.detail == "no configured key is usable (key 1: UNAUTHORIZED; key 2: UNAUTHORIZED; key 3: UNAUTHORIZED)"
    )
