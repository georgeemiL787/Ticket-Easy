"""The key budget: the provider's budget comes from the keys that are actually usable, never from the configured
count (V-16, no real network).

What V4 got wrong: the limiter multiplied the per-key numbers by the number of CONFIGURED keys, so six keys whose
organization is restricted multiplied a budget nobody could spend, and the run spent its requests on 400/429
answers. What V5 guarantees, one test per guarantee:

- a key the provider refuses (revoked, restricted organization) is out of the budget;
- a rate-limited, unavailable or quota-exhausted key is out while its cooldown runs, and back afterwards;
- the budget owner (the shared limiter, the in-flight cap) is retuned when the eligible count changes;
- nothing is sent when no key is eligible (NO_USABLE_KEY, not retryable, fail closed);
- a refused key may be tried again after the re-check window (a restriction can be lifted);
- concurrent health changes cannot corrupt the count;
- the snapshot for reports never names a key;
- AGENT_LLM_BUDGET_BY_HEALTH=0 keeps the old per-configured-key numbers (backward compatible).
"""

import asyncio
import json
from typing import Any

import httpx
import pytest

from agent_service.adapters.key_budget import (
    EXHAUSTED_COOLDOWN_S,
    RECHECK_AFTER_S,
    KeyBudget,
    KeyState,
    classify_response,
)
from agent_service.adapters.llm import OpenAICompatibleLLM
from agent_service.adapters.llm_limits import RateLimiter
from agent_service.adapters.llm_registry import LLMRegistry
from agent_service.adapters.provider_health import SemaphoreRegistry
from agent_service.contracts.errors import UpstreamError

URL = "https://api.groq.com/openai/v1"
MODEL = "qwen/qwen3.8-27b"
GROQ_ENV = {
    "AGENT_LLM": "openai",
    "AGENT_LLM_BASE_URL": URL,
    "AGENT_LLM_MODEL": MODEL,
}


def settings(env: dict[str, str]) -> Any:
    from agent_service.config import Settings

    return Settings.from_env({**GROQ_ENV, **env})


def answer(content: str = '{"ok": true}') -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


def restricted() -> httpx.Response:
    return httpx.Response(400, json={"error": {"code": "organization_restricted", "message": "org restricted"}})


def rate_limited(retry_after: str | None = None) -> httpx.Response:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    return httpx.Response(429, text="rate limit exceeded", headers=headers)


class KeyServer:
    """A fake provider that answers by which key the request names."""

    def __init__(self, by_key: dict[str, list[httpx.Response]]) -> None:
        self.by_key = {key: list(queue) for key, queue in by_key.items()}
        self.keys: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = request.headers.get("authorization", "").removeprefix("Bearer ")
        self.keys.append(key)
        queue = self.by_key.get(key)
        return queue.pop(0) if queue else answer()

    def sent(self) -> int:
        return len(self.keys)


def client(
    server: KeyServer,
    keys: str,
    *,
    budget: KeyBudget | None = None,
    limiter: RateLimiter | None = None,
    sleep: Any = asyncio.sleep,
) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(
        base_url=URL,
        model=MODEL,
        api_key=keys,
        timeout_s=5.0,
        transport=httpx.MockTransport(server),
        budget=budget,
        limiter=limiter,
        sleep=sleep,
    )


async def ask(llm: OpenAICompatibleLLM) -> dict[str, Any]:
    return await llm.complete_json(system="s", user="u", schema_hint={})


def no_wait(seconds: float) -> Any:
    """A sleep for the tests that must not wait real seconds; the caller records what was asked."""
    waits: list[float] = []

    async def fast(_seconds: float) -> None:
        waits.append(_seconds)

    fast.waits = waits  # type: ignore[attr-defined]
    return fast


# ---- the states and the counts ----


async def test_an_unobserved_or_healthy_key_counts_and_a_refused_key_does_not() -> None:
    budget = KeyBudget(configured=3)
    assert budget.eligible_now() == 3  # optimistic until the provider says otherwise
    await budget.record(1, "unauthorized")
    assert budget.eligible_now() == 2 and not budget.may_send(1)
    await budget.record(2, "restricted")
    assert budget.eligible_now() == 1 and not budget.may_send(2)
    await budget.record(3, "success")
    assert budget.eligible_now() == 1 and budget.may_send(3)


async def test_a_rate_limited_key_cools_down_for_the_retry_after_the_provider_gave() -> None:
    now = [1000.0]
    budget = KeyBudget(configured=1, clock=lambda: now[0])
    await budget.record(1, "rate_limited", retry_after_s=30)
    assert not budget.may_send(1)
    now[0] += 29
    assert not budget.may_send(1)  # the cooldown is still running
    now[0] += 2
    assert budget.may_send(1) and budget.eligible_now() == 1  # it may be tried again


async def test_a_rate_limited_key_without_retry_after_cools_down_for_a_minute() -> None:
    now = [0.0]
    budget = KeyBudget(configured=1, clock=lambda: now[0])
    await budget.record(1, "rate_limited")
    now[0] += 59
    assert not budget.may_send(1)
    now[0] += 2
    assert budget.may_send(1)


async def test_a_quota_exhausted_key_cools_down_for_hours() -> None:
    now = [0.0]
    budget = KeyBudget(configured=1, clock=lambda: now[0])
    await budget.record(1, "exhausted")
    assert budget.snapshot()["states"] == {"exhausted": 1}
    now[0] += EXHAUSTED_COOLDOWN_S - 5
    assert not budget.may_send(1)  # an organization cap that ran out does not come back within the hour
    now[0] += 6
    assert budget.may_send(1)


async def test_an_unavailable_key_cools_down_briefly() -> None:
    now = [0.0]
    budget = KeyBudget(configured=1, clock=lambda: now[0])
    await budget.record(1, "unavailable")
    now[0] += 29
    assert not budget.may_send(1)
    now[0] += 2
    assert budget.may_send(1)


async def test_a_refused_key_gets_one_more_chance_after_the_recheck_window() -> None:
    now = [0.0]
    budget = KeyBudget(configured=2, clock=lambda: now[0])
    await budget.record(1, "unauthorized")
    await budget.record(2, "restricted")
    assert budget.eligible_now() == 0 and budget.all_refused()
    now[0] += RECHECK_AFTER_S - 5
    assert budget.eligible_now() == 0  # not yet: a restriction is not lifted every minute
    now[0] += 6
    assert budget.eligible_now() == 2  # lazily re-tried: the budget learns the truth from the answer


async def test_a_plain_bad_request_says_nothing_about_the_key() -> None:
    budget = KeyBudget(configured=1)
    await budget.record(1, "bad_request")
    assert budget.eligible_now() == 1 and budget.snapshot()["states"] == {"unknown": 1}


# ---- fail closed, and hearing about changes ----


async def test_the_budget_owner_hears_every_change_of_the_eligible_count() -> None:
    seen: list[int] = []

    async def on_change(eligible: int) -> None:
        seen.append(eligible)

    budget = KeyBudget(configured=2, on_change=on_change)
    await budget.record(1, "restricted")
    await budget.record(2, "restricted")
    await budget.record(1, "success")
    assert seen == [1, 0, 1]


async def test_nothing_is_sent_when_no_key_is_eligible_and_one_is_cooling_down() -> None:
    server = KeyServer({})
    budget = KeyBudget(configured=2)
    await budget.record(1, "unauthorized")
    await budget.record(2, "rate_limited", retry_after_s=60)
    fast = no_wait(0)
    llm = client(server, "gsk-a,gsk-b", budget=budget, sleep=fast)
    with pytest.raises(UpstreamError) as raised:
        await ask(llm)
    assert raised.value.code == "NO_USABLE_KEY"
    assert raised.value.retryable is False  # fail closed: fall back, do not hammer the provider
    assert server.sent() == 0  # not one request was spent on keys that are out
    assert fast.waits and all(w <= 6.0 for w in fast.waits)  # the rounds still paced themselves politely


async def test_every_key_refused_gives_the_provider_s_answer_not_a_refusal_of_ours() -> None:
    server = KeyServer({"gsk-a": [restricted()], "gsk-b": [restricted()]})
    llm = client(server, "gsk-a,gsk-b")
    with pytest.raises(UpstreamError) as raised:
        await ask(llm)
    assert raised.value.code == "BAD_REQUEST"  # the caller turns it into a permanent refusal, as in V4
    assert server.sent() == 2


async def test_a_cooldown_that_expires_within_the_rounds_is_used_again() -> None:
    server = KeyServer({"gsk-a": [rate_limited("1"), answer()], "gsk-b": [rate_limited("2")]})
    llm = client(server, "gsk-a,gsk-b")
    result = await ask(llm)  # the one-second cooldown of the first key fits inside the call's own pacing
    assert result == {"ok": True}
    assert server.keys == ["gsk-a", "gsk-b", "gsk-a"]  # and the cooled-down key is the one that answered


# ---- the rotation skips what is out ----


async def test_a_rate_limited_key_is_skipped_while_its_cooldown_runs() -> None:
    server = KeyServer({"gsk-a": [rate_limited("30")]})
    llm = client(server, "gsk-a,gsk-b")
    await ask(llm)  # the first key is rate-limited: the same round moves on to the second
    assert server.keys == ["gsk-a", "gsk-b"]
    await ask(llm)  # the cooldown still runs: the rotation does not even try the first key again
    assert server.keys == ["gsk-a", "gsk-b", "gsk-b"]


async def test_a_restricted_key_is_not_asked_again_until_the_window_runs_out() -> None:
    server = KeyServer({"gsk-a": [restricted()], "gsk-b": [answer(), answer()]})
    llm = client(server, "gsk-a,gsk-b")
    await ask(llm)
    assert server.keys == ["gsk-a", "gsk-b"]
    await ask(llm)
    assert server.keys == ["gsk-a", "gsk-b", "gsk-b"]  # one bad key must not cost a request every call


# ---- the registry retunes its numbers ----


async def test_the_registry_takes_a_restricted_key_out_of_the_request_budget() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "").removeprefix("Bearer ") == "gsk-restricted":
            return restricted()
        return answer()

    reg = LLMRegistry(
        settings({"AGENT_LLM_API_KEY": "gsk-restricted,gsk-good", "AGENT_LLM_RPM_WRITER": "30"}),
        transport=httpx.MockTransport(handler),
    )
    url, model = GROQ_ENV["AGENT_LLM_BASE_URL"], GROQ_ENV["AGENT_LLM_MODEL"]
    limiter = reg._limiters.get(url, model)
    assert limiter is not None and limiter.rpm == 60  # two configured keys, per the per-key numbers
    await ask(reg.llm_for("writer"))  # the first key is refused: the budget learns it within the same call
    assert limiter.rpm == 30  # the retune: one usable key instead of two
    assert reg.reliability()["key_budgets"][url.rstrip("/")]["states"]["restricted"] == 1


async def test_with_budget_by_health_off_the_old_numbers_stand() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization", "").removeprefix("Bearer ") == "gsk-restricted":
            return restricted()
        return answer()

    reg = LLMRegistry(
        settings(
            {
                "AGENT_LLM_API_KEY": "gsk-restricted,gsk-good",
                "AGENT_LLM_RPM_WRITER": "30",
                "AGENT_LLM_BUDGET_BY_HEALTH": "0",
            }
        ),
        transport=httpx.MockTransport(handler),
    )
    url, model = GROQ_ENV["AGENT_LLM_BASE_URL"], GROQ_ENV["AGENT_LLM_MODEL"]
    limiter = reg._limiters.get(url, model)
    assert limiter is not None
    await ask(reg.llm_for("writer"))
    assert limiter.rpm == 60  # the off-knob keeps the per-configured-key numbers (backward compatible)


async def test_concurrent_health_changes_cannot_corrupt_the_count() -> None:
    budget = KeyBudget(configured=8)
    outcomes = ["success"] * 4 + ["restricted"] * 4
    await asyncio.gather(*(budget.record(index + 1, outcome) for index, outcome in enumerate(outcomes)))
    assert budget.eligible_now() == 4
    assert budget.snapshot()["states"] == {"healthy": 4, "restricted": 4}
    storm = ["rate_limited", "unavailable", "exhausted", "success"] * 4
    await asyncio.gather(*(budget.record(index % 8 + 1, outcome) for index, outcome in enumerate(storm)))
    assert 0 <= budget.eligible_now() <= 8  # whatever the interleaving, the count stays a count


def test_the_snapshot_never_names_a_key() -> None:
    budget = KeyBudget(configured=2)
    assert "gsk" not in json.dumps(budget.snapshot())
    assert set(budget.snapshot()) == {"configured", "eligible", "states", "cooling_down_s"}


# ---- the in-flight cap follows the keys ----


def test_the_in_flight_cap_follows_the_eligible_keys_but_never_above_the_configured_maximum() -> None:
    caps = SemaphoreRegistry(4)
    first = caps.get(URL)
    assert first is not None
    caps.retune(URL, 7)  # more eligible keys than slots: the operator's maximum still holds
    assert caps.get(URL) is first
    caps.retune(URL, 1)
    second = caps.get(URL)
    assert second is not None and second is not first and second._value == 1


# ---- what the provider's answers say about a key ----


@pytest.mark.parametrize(
    ("response", "outcome", "retry_after"),
    [
        (httpx.Response(200), "success", None),
        (httpx.Response(429, text="rate limit exceeded", headers={"retry-after": "12"}), "rate_limited", 12.0),
        (httpx.Response(429, text="Tokens per day (TPD) limit reached"), "exhausted", None),
        (httpx.Response(401, text="bad key"), "unauthorized", None),
        (httpx.Response(403, text="forbidden"), "unauthorized", None),
        (httpx.Response(500, text="boom"), "unavailable", None),
        (httpx.Response(400, json={"error": {"code": "organization_restricted"}}), "restricted", None),
        (httpx.Response(400, json={"error": {"code": "invalid_api_key"}}), "unauthorized", None),
        (httpx.Response(400, text="nonsense arguments"), "bad_request", None),
    ],
)  # fmt: skip
def test_the_provider_s_answers_are_classified(
    response: httpx.Response, outcome: str, retry_after: float | None
) -> None:
    assert classify_response(response) == (outcome, retry_after)


# ---- the unknowns are never counted twice ----


def test_a_configured_count_below_one_is_raised_to_one() -> None:
    assert KeyBudget(configured=0).configured == 1
    assert KeyBudget(configured=-2).eligible_now() == 1


# ---- the state enum is for reports ----


def test_the_state_names_are_the_ones_the_reports_use() -> None:
    assert [state.value for state in KeyState] == [
        "unknown", "healthy", "rate_limited", "unavailable", "exhausted", "invalid", "restricted",
    ]  # fmt: skip
