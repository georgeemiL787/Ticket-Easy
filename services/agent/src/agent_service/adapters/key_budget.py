"""Automatic provider budgeting from the keys that are actually usable (V-16, V5).

V4 computed the per-minute budget from the number of CONFIGURED keys (`per-key limit x key count`), so six keys
whose organization is restricted silently multiplied a budget nobody could spend, and every one of those requests
came back as a 400/429: wasted attempts, and an operator who had to maintain AGENT_LLM_USABLE_KEYS by hand. V5:

- learns each key's health from the outcomes of real requests (and from the cheap preflight GET /models, never a
  model prompt): healthy, rate-limited (with cooldown), temporarily unavailable, quota-exhausted, invalid
  (revoked), restricted (organization);
- refuses to count restricted or unusable keys as capacity: the budget owner (the shared per-model limiter and
  the per-host in-flight cap) is retuned whenever the count of eligible keys changes;
- keeps the token budget an ORGANIZATION budget: several keys of one organization must not multiply a shared
  token quota (the 200,000 tokens-per-day cap is per organization, as the live runs measured);
- fails closed: when no key is eligible, nothing is sent to the provider;
- recovers lazily: a cooldown that expires makes the key eligible again, and a key the provider refused once gets
  one cheap chance again after RECHECK_AFTER_S (a restriction can be lifted).

No key material is ever stored or reported here: keys are identified by their position in the rotation list, and
the snapshot only names states.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx

RECHECK_AFTER_S = 600.0  # a refused key (revoked, restricted organization) may be tried again after this long
UNAVAILABLE_COOLDOWN_S = 30.0  # a 5xx or a timeout: the provider is probably coming back quickly
RATE_LIMIT_COOLDOWN_S = 60.0  # a 429 without a usable Retry-After
EXHAUSTED_COOLDOWN_S = 3600.0  # an organization quota ran out (per day): retrying sooner cannot help
_QUOTA = re.compile(r"quota|tokens per day|\btpd\b|daily", re.I)
SERVICE = "llm"


class KeyState(StrEnum):
    """What the provider last said about one key. UNKNOWN: nothing has been observed yet."""

    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    RATE_LIMITED = "rate_limited"
    UNAVAILABLE = "unavailable"
    EXHAUSTED = "exhausted"  # the organization's token quota is used up (a per-day cap)
    INVALID = "invalid"  # the provider refused the credential itself (revoked, deactivated, bad key)
    RESTRICTED = "restricted"  # the key's organization is not allowed to use this provider/model


# states that only cool down for a while (as opposed to a credential the provider refuses outright)
_TRANSIENT = frozenset({KeyState.RATE_LIMITED, KeyState.UNAVAILABLE, KeyState.EXHAUSTED})


@dataclass
class KeyHealth:
    state: KeyState = KeyState.UNKNOWN
    until: float = 0.0  # when the cooldown ends (monotonic clock); 0: not cooling down
    since: float = 0.0  # when the state was last set (monotonic clock)


def classify_response(response: httpx.Response) -> tuple[str, float | None]:
    """The budget outcome of one provider answer, with the Retry-After when the provider gave one."""
    retry_after: float | None = None
    try:
        asked = float(response.headers.get("retry-after", ""))
        retry_after = asked if asked > 0 else None
    except ValueError:
        pass
    if response.status_code == 200:
        return "success", None
    if response.status_code == 429:
        return ("exhausted", retry_after) if _QUOTA.search(response.text[:2000]) else ("rate_limited", retry_after)
    if response.status_code in (401, 403):
        return "unauthorized", None
    if response.status_code >= 500:
        return "unavailable", None
    if response.status_code >= 400:
        text = response.text[:2000]
        if "organization_restricted" in text:
            return "restricted", None
        if re.search(r"invalid_api_key|account_deactivated|invalid key", text, re.I):
            return "unauthorized", None
    return "bad_request", None


class KeyBudget:
    """The health of one provider host's configured keys and the capacity they support.

    `record` takes the outcome of one request (the caller says which key it used, by position in the list); when
    the count of eligible keys changes, `on_change(eligible_count)` is awaited once, so the budget owner (the
    shared limiter and the in-flight cap) is retuned under the registry's lock. Everything is safe to call from
    concurrent requests: the state changes happen under one asyncio lock.
    """

    def __init__(
        self,
        *,
        configured: int,
        clock: Callable[[], float] = time.monotonic,
        on_change: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        self.configured = max(1, configured)
        self._clock = clock
        self._on_change = on_change
        self._lock = asyncio.Lock()
        self._keys: list[KeyHealth] = [KeyHealth() for _ in range(self.configured)]
        self._notified = self.eligible_now()

    # ---- recording outcomes ----

    async def record(self, index: int, outcome: str, *, retry_after_s: float | None = None) -> None:
        """The request on key `index` (1-based position in the rotation) ended in `outcome`."""
        if not 1 <= index <= self.configured:
            return
        state, cooldown = {
            "success": (KeyState.HEALTHY, 0.0),
            "rate_limited": (KeyState.RATE_LIMITED, retry_after_s or RATE_LIMIT_COOLDOWN_S),
            "unavailable": (KeyState.UNAVAILABLE, UNAVAILABLE_COOLDOWN_S),
            "timeout": (KeyState.UNAVAILABLE, UNAVAILABLE_COOLDOWN_S),
            "exhausted": (KeyState.EXHAUSTED, EXHAUSTED_COOLDOWN_S),
            "unauthorized": (KeyState.INVALID, RECHECK_AFTER_S),
            "restricted": (KeyState.RESTRICTED, RECHECK_AFTER_S),
        }.get(outcome, (None, 0.0))  # a plain bad request says nothing about the key: leave its state alone
        async with self._lock:
            if state is not None:
                now = self._clock()
                self._keys[index - 1] = KeyHealth(state=state, until=now + cooldown, since=now)
            await self._refresh_locked()

    async def seed(self, index: int, state: KeyState) -> None:
        """A preflight probe's verdict, before any request is spent (the cheap way to learn health)."""
        if not 1 <= index <= self.configured:
            return
        async with self._lock:
            now = self._clock()
            self._keys[index - 1] = KeyHealth(state=state, until=now, since=now)
            await self._refresh_locked()

    async def _refresh_locked(self) -> None:
        eligible = self.eligible_now()
        if eligible != self._notified and self._on_change is not None:
            self._notified = eligible
            await self._on_change(eligible)

    async def reset_refused(self) -> None:
        """Give keys the provider refused one more chance (a restriction can be lifted): the V4 behavior."""
        async with self._lock:
            now = self._clock()
            for index, health in enumerate(self._keys, start=1):
                if health.state in (KeyState.INVALID, KeyState.RESTRICTED):
                    self._keys[index - 1] = KeyHealth(state=KeyState.UNKNOWN, until=now, since=now)
            await self._refresh_locked()

    # ---- reading ----

    def eligible_now(self) -> int:
        """How many keys may be used at once: healthy or unobserved, plus cooldowns that have run out."""
        now = self._clock()
        count = 0
        for health in self._keys:
            if health.state in (KeyState.UNKNOWN, KeyState.HEALTHY):
                count += 1
            elif health.until and now >= health.until:  # the cooldown expired: the key may be tried again
                count += 1
        return count

    def any_cooldown(self) -> bool:
        """True when at least one key is merely cooling down (as opposed to being refused outright)."""
        now = self._clock()
        return any(health.state in _TRANSIENT and health.until > now for health in self._keys)

    def may_send(self, index: int) -> bool:
        """May this key be used right now? (The rotation skips the rest.)"""
        if not 1 <= index <= self.configured:
            return False
        health = self._keys[index - 1]
        if health.state in (KeyState.UNKNOWN, KeyState.HEALTHY):
            return True
        return bool(health.until) and self._clock() >= health.until

    def all_refused(self) -> bool:
        """True when every key is INVALID or RESTRICTED within its re-check window: nothing left to try."""
        now = self._clock()
        return all(
            health.state in (KeyState.INVALID, KeyState.RESTRICTED) and health.until > now for health in self._keys
        )

    def snapshot(self) -> dict[str, Any]:
        """The states for a report: no key material, no prompt, no timing beyond the cooldowns left."""
        now = self._clock()
        by_state: dict[str, int] = {}
        cooling: dict[str, int] = {}
        for index, health in enumerate(self._keys, start=1):
            by_state[health.state.value] = by_state.get(health.state.value, 0) + 1
            if health.until > now and health.state not in (KeyState.UNKNOWN, KeyState.HEALTHY):
                cooling[f"key_{index}"] = round(health.until - now, 1)
        return {
            "configured": self.configured,
            "eligible": self.eligible_now(),
            "states": dict(sorted(by_state.items())),
            "cooling_down_s": dict(sorted(cooling.items())),
        }
