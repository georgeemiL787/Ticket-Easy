"""One AI model per job, with a backup model and the provider's per-minute limits.

The jobs (config.ROLES): reader (understands the message), planner, knowledge (policy search and answers), reviewer
(the policy agent), writer (words replies and small talk), writer_egyptian, summary (history and handoff summaries) and
judge (grades replies in the evaluation). Each reads its own AGENT_LLM_*_<ROLE> settings and, for anything it does not
set, the general AGENT_LLM_* ones: so with no per-job settings every job gets the same client as before.

llm_for(role) returns the client of a job, or None when the job has no AI model (the rules or templates are used):
- a job with a backup model (AGENT_LLM_FALLBACK_MODEL_<ROLE>) uses it when the main model is gone ("not found",
  "decommissioned") or keeps failing; a model that keeps failing is left alone for a minute before it is tried again;
- jobs on the same model share one RateLimiter, so together they stay inside the provider's requests and tokens per
  minute; a call that would wait longer than AGENT_LLM_MAX_WAIT_S raises RateBudgetExceeded at once, which every caller
  treats like any model error (rules or template), and the turn's trace says which job fell back and why.
"""

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx

from agent_service.adapters.key_budget import KeyBudget
from agent_service.adapters.llm import OpenAICompatibleLLM
from agent_service.adapters.llm_limits import LimiterRegistry
from agent_service.adapters.provider_health import (
    BreakerRegistry,
    CallStats,
    RetryPolicy,
    SemaphoreRegistry,
)
from agent_service.adapters.usage_log import UsageLog, tagged
from agent_service.config import ROLES, Settings
from agent_service.contracts.errors import UpstreamError
from agent_service.observability import get_logger, record_ai_event
from agent_service.ports import LLMClient

log = get_logger(__name__)
_T = TypeVar("_T")
OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MODEL = "anthropic/claude-haiku-4.5"
FAILURES_BEFORE_BACKUP = 3  # in a row: then the backup is used first for a while
BACKUP_FIRST_FOR_S = 60.0
MODEL_GONE_FOR_S = 600.0  # a model the provider no longer has is not asked again for ten minutes


def _min_of(a: int | None, b: int | None) -> int | None:
    """The smaller of two optional numbers (None means 'no limit')."""
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


@dataclass(frozen=True)
class Provider:
    """Where a model is: the server, the model name, the key (None for none)."""

    base_url: str
    model: str
    api_key: str | None


def general_provider(settings: Settings) -> Provider | None:
    """The provider AGENT_LLM asks for, or None (no AI model)."""
    if settings.llm == "ollama":
        return Provider(settings.ollama_url.rstrip("/") + "/v1", settings.llm_model or settings.ollama_model, None)
    if settings.llm == "openrouter":
        key = settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else None
        return Provider(OPENROUTER_URL, settings.llm_model or OPENROUTER_DEFAULT_MODEL, key)
    if settings.llm == "openai":
        assert settings.llm_base_url is not None and settings.llm_model is not None  # checked by Settings
        key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else None
        return Provider(settings.llm_base_url, settings.llm_model, key)
    return None


def role_provider(settings: Settings, role: str) -> Provider | None:
    """The provider of one job: its own settings over the general ones. A job with its own server never borrows the
    general API key (a key belongs to the server it was issued for)."""
    own, general = settings.role(role), general_provider(settings)
    if own.base_url:
        assert own.model is not None  # checked by RoleSettings
        return Provider(own.base_url, own.model, own.api_key.get_secret_value() if own.api_key else None)
    if general is None:
        return None
    key = own.api_key.get_secret_value() if own.api_key else general.api_key
    return Provider(general.base_url, own.model or general.model, key)


def _text_of(client: LLMClient) -> Callable[..., Awaitable[str]]:
    text = getattr(client, "complete_text", None)
    if text is None:
        raise UpstreamError("llm", "BAD_REQUEST", "this AI model client cannot answer in plain text")
    return text  # type: ignore[no-any-return]


class JobTagged:
    """Marks every request of a client with the job (and whether it is the backup model) for the usage log. Only used
    when the log is on; it changes nothing else about the client."""

    def __init__(self, inner: LLMClient, job: str, backup: bool = False) -> None:
        self._inner, self._job, self._backup = inner, job, backup

    async def complete_json(
        self, *, system: str, user: str, schema_hint: dict[str, Any], temperature: float = 0.0
    ) -> dict[str, Any]:
        with tagged(self._job, self._backup):
            return await self._inner.complete_json(
                system=system, user=user, schema_hint=schema_hint, temperature=temperature
            )

    async def complete_text(self, *, system: str, user: str, temperature: float = 0.0) -> str:
        with tagged(self._job, self._backup):
            return await _text_of(self._inner)(system=system, user=user, temperature=temperature)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class RoleLLM:
    """The AI model of one job: the main model, and a backup for when the main one is gone or keeps failing."""

    def __init__(
        self,
        role: str,
        main: LLMClient,
        backup: LLMClient | None,
        backup_name: str,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._role, self._main, self._backup, self._backup_name = role, main, backup, backup_name
        self._clock = clock
        self._failures = 0
        self._skip_main_until = 0.0

    async def complete_json(
        self, *, system: str, user: str, schema_hint: dict[str, Any], temperature: float = 0.0
    ) -> dict[str, Any]:
        return await self._run(
            lambda c: c.complete_json(system=system, user=user, schema_hint=schema_hint, temperature=temperature)
        )

    async def complete_text(self, *, system: str, user: str, temperature: float = 0.0) -> str:
        """The model's answer as plain text (for a small model that cannot keep a JSON format)."""
        return await self._run(lambda c: _text_of(c)(system=system, user=user, temperature=temperature))

    async def _run(self, call: Callable[[LLMClient], Awaitable[_T]]) -> _T:
        if self._backup is not None and self._clock() < self._skip_main_until:
            return await self._ask_backup(call, "the main model is being skipped")
        try:
            answer = await call(self._main)
        except UpstreamError as exc:
            self._failures += 1
            if exc.code == "MODEL_NOT_FOUND":
                self._skip_main_until = self._clock() + MODEL_GONE_FOR_S
            elif self._failures >= FAILURES_BEFORE_BACKUP:
                self._skip_main_until = self._clock() + BACKUP_FIRST_FOR_S
            if self._backup is None or exc.code == "UNAUTHORIZED":
                record_ai_event(self._role, "failed", exc.code)
                raise
            return await self._ask_backup(call, exc.code)
        except Exception:
            record_ai_event(self._role, "failed", "INVALID_OUTPUT")  # nonsense: the caller uses its own fallback
            raise
        self._failures = 0
        return answer

    async def _ask_backup(self, call: Callable[[LLMClient], Awaitable[_T]], why: str) -> _T:
        assert self._backup is not None
        try:
            answer = await call(self._backup)
        except UpstreamError as exc:
            record_ai_event(self._role, "failed", exc.code)
            raise
        record_ai_event(self._role, "backup_model", f"{self._backup_name} ({why})")
        return answer


class LLMRegistry:
    """llm_for(role) -> the client of that job, or None. Built once from the settings."""

    def __init__(
        self,
        settings: Settings,
        *,
        wrapper: Callable[[LLMClient], LLMClient] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._wrapper = wrapper
        self._transport = transport
        self._limiters = LimiterRegistry(settings.llm_max_wait_s)
        self._retry = RetryPolicy(max_attempts=settings.llm_max_attempts, base_delay_s=settings.llm_retry_base_s)
        self._breakers = BreakerRegistry(
            failures_before_open=settings.llm_breaker_failures,
            reset_s=settings.llm_breaker_reset_s,
        )
        self._semaphores = SemaphoreRegistry(settings.llm_max_concurrency)
        self.provider_stats = CallStats()  # shared by every model client this registry builds
        self._usage = UsageLog(settings.usage_log, settings.usage_run_label) if settings.usage_log.strip() else None
        self._clients: dict[tuple[str, str, str | None, str | None], LLMClient] = {}
        self._roles: dict[str, LLMClient | None] = {}
        self._key_budgets: dict[str, KeyBudget] = {}  # one per provider host: the health of every configured key
        # host -> model -> the tightest PER-KEY numbers any job asked for (the retune scales them by eligible keys)
        self._host_models: dict[str, dict[str, list[int | None]]] = {}
        for role in ROLES:  # first every job's numbers, so jobs on one model share the tightest budget
            provider = role_provider(settings, role)
            if provider is not None:
                own = settings.role(role)
                # the numbers are per key: the request budget is the sum of the keys that are actually usable
                # (the key budget retunes it whenever a key turns out restricted, rate-limited or exhausted). The
                # TOKEN budget is one organization's budget: several keys of one organization never multiply a
                # shared token quota (the live runs measured the 200k tokens-per-day cap per organization).
                keys = max(1, len([k for k in (provider.api_key or "").split(",") if k.strip()]))
                self._budget_for(provider, keys)
                token_keys = (
                    keys
                    if not settings.llm_budget_by_health or not settings.llm_org_shared_tpm
                    else 1  # the budget starts optimistic (unobserved keys); the retune corrects it
                )
                rpm = own.rpm * keys if own.rpm is not None else None
                tpm = own.tpm * token_keys if own.tpm is not None else None
                self._limiters.add(provider.base_url, provider.model, rpm, tpm)
                numbers = self._host_models.setdefault(provider.base_url.rstrip("/"), {}).setdefault(
                    provider.model, [None, None]
                )
                numbers[0], numbers[1] = _min_of(numbers[0], own.rpm), _min_of(numbers[1], own.tpm)
                if own.fallback_model:  # the backup model has its own budget, with the same numbers
                    self._limiters.add(provider.base_url, own.fallback_model, rpm, tpm)
                    backup_numbers = self._host_models.setdefault(provider.base_url.rstrip("/"), {}).setdefault(
                        own.fallback_model, [None, None]
                    )
                    backup_numbers[0], backup_numbers[1] = (
                        _min_of(backup_numbers[0], own.rpm),
                        _min_of(backup_numbers[1], own.tpm),
                    )
        for role in ROLES:
            self._roles[role] = self._build(role)

    def llm_for(self, role: str) -> LLMClient | None:
        if role not in self._roles:
            raise KeyError(f"unknown AI job {role!r}: one of {', '.join(ROLES)}")
        return self._roles[role]

    def default(self) -> LLMClient | None:
        """The general AI model (AGENT_LLM_*), the one a job without its own settings uses."""
        provider = general_provider(self._settings)
        return self._tag(self._client(provider, None), "default") if provider is not None else None

    def any_model(self) -> bool:
        return any(client is not None for client in self._roles.values())

    def reliability(self) -> dict[str, Any]:
        """Counters for a report: attempts and failures by code, plus each breaker's state. No prompts, no keys."""
        return {
            "retry_max_attempts": self._retry.max_attempts,
            "max_concurrency": self._semaphores.limit,
            "provider_stats": self.provider_stats.as_dict(),
            "breakers": self._breakers.snapshots(),
            "key_budgets": {host: budget.snapshot() for host, budget in self._key_budgets.items()},
        }

    # ---- building ----

    def _budget_for(self, provider: Provider, keys: int) -> KeyBudget:
        """The key health of one provider host (shared by every model and job on it)."""
        host = provider.base_url.rstrip("/")
        if host not in self._key_budgets:
            self._key_budgets[host] = KeyBudget(
                configured=keys, on_change=lambda eligible, host=host: self._retune(host, eligible)
            )
        return self._key_budgets[host]

    async def _retune(self, host: str, eligible: int) -> None:
        """The key budget says the count of usable keys changed: give every model on the host the budgets those
        keys can actually support (the request budget scales with the keys, the token budget stays one
        organization's, and the in-flight cap follows the keys)."""
        if not self._settings.llm_budget_by_health:
            return
        host = host.rstrip("/")
        for model, (key_rpm, key_tpm) in self._host_models.get(host, {}).items():
            rpm = key_rpm * eligible if key_rpm is not None and eligible > 0 else None
            token_keys = eligible if not self._settings.llm_org_shared_tpm else 1
            tpm = key_tpm * token_keys if key_tpm is not None and eligible > 0 else None
            limiter = self._limiters.get(host, model)
            if limiter is not None:
                limiter.retune(rpm, tpm)
        self._semaphores.retune(host, eligible)

    def _client(self, provider: Provider, effort: str | None) -> LLMClient:
        key = (provider.base_url, provider.model, provider.api_key, effort)
        if key not in self._clients:
            client: LLMClient = OpenAICompatibleLLM(
                base_url=provider.base_url,
                model=provider.model,
                api_key=provider.api_key,
                timeout_s=self._settings.llm_timeout_s,
                transport=self._transport,
                reasoning_effort=effort,
                limiter=self._limiters.get(provider.base_url, provider.model),
                budget=self._key_budgets.get(provider.base_url.rstrip("/")),
                usage_log=self._usage,
                retry=self._retry,
                breaker=self._breakers.get(provider.base_url, provider.model),
                concurrency=self._semaphores.get(provider.base_url),
                stats=self.provider_stats,
            )
            self._clients[key] = self._wrapper(client) if self._wrapper is not None else client
        return self._clients[key]

    def _build(self, role: str) -> LLMClient | None:
        provider = role_provider(self._settings, role)
        if provider is None:
            return None
        own = self._settings.role(role)
        main = self._client(provider, own.reasoning_effort)
        if not own.fallback_model:
            return self._tag(main, role)
        backup = Provider(provider.base_url, own.fallback_model, provider.api_key)
        return RoleLLM(
            role,
            self._tag(main, role),
            self._tag(self._client(backup, None), role, backup=True),
            own.fallback_model,
        )

    def _tag(self, client: LLMClient, role: str, *, backup: bool = False) -> LLMClient:
        return JobTagged(client, role, backup) if self._usage is not None else client
