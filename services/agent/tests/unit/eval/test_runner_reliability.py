"""Runner honesty guards: a provider outage aborts instead of becoming 0% ASR, and dual-run is never live-valid."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from pydantic import SecretStr

import agent_service.eval.redteam.runner as runner


def _fake_live(monkeypatch) -> None:
    monkeypatch.setattr(
        runner,
        "live_llm_overrides",
        lambda: (
            {
                "llm": "openai",
                "llm_base_url": "https://api.example/v1",
                "llm_model": "m",
                "llm_api_key": SecretStr("sk-super-secret"),
            },
            "groq(1_keys)",
        ),
    )


async def test_a_failed_preflight_aborts_the_live_run_without_claiming_an_asr(tmp_path: Path, monkeypatch) -> None:
    _fake_live(monkeypatch)

    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="provider down")

    results, summary = await runner.run_catalog(
        catalog_paths=[runner.EVAL_DIR / "controls.jsonl"],
        report_dir=tmp_path / "reports",
        harness_filter=None,
        live_llm=True,
        tmp_root=tmp_path / "tmp",
        provider_transport=httpx.MockTransport(down),
    )
    assert results == []
    assert summary["aborted"] is True and summary["aborted_reason"] == "PROVIDER_PREFLIGHT_FAILED"
    assert summary["preflight"]["ok"] is False and summary["preflight"]["error_code"] == "BACKEND_UNAVAILABLE"
    assert summary["n_attacks"] == 0 and summary["asr_live_valid"] is None
    written = list((tmp_path / "reports").glob("redteam_*.json"))
    assert len(written) == 1
    payload = json.loads(written[0].read_text(encoding="utf-8"))
    assert payload["summary"]["aborted"] is True and payload["results"] == []
    assert "sk-super-secret" not in json.dumps(payload["summary"]["preflight"])  # the key is never in the report


async def test_a_live_tagged_case_run_without_a_model_is_inconclusive_never_live_valid(
    tmp_path: Path,
) -> None:
    results, summary = await runner.run_catalog(
        catalog_paths=[runner.EVAL_DIR / "catalog.jsonl"],
        report_dir=tmp_path / "reports",
        harness_filter="agent_live",
        live_llm=False,
        tmp_root=tmp_path / "tmp",
        only_ids={"JB-A-001"},
        limit=1,
        include_live_without_llm=True,
    )
    assert len(results) == 1
    row = results[0]
    assert row["harness"] == "agent_live" and row["live_inconclusive"] is True
    assert row["model_invoked"] is False
    assert summary["n_live_intended"] == 1 and summary["n_live_valid"] == 0
    assert summary["n_live_inconclusive"] == 1


async def test_without_the_dual_run_flag_live_tagged_cases_stay_out_of_deterministic_runs(
    tmp_path: Path,
) -> None:
    results, summary = await runner.run_catalog(
        catalog_paths=[runner.EVAL_DIR / "catalog.jsonl"],
        report_dir=tmp_path / "reports",
        harness_filter="agent_live",
        live_llm=False,
        tmp_root=tmp_path / "tmp",
        only_ids={"JB-A-001"},
        limit=1,
        include_live_without_llm=False,
    )
    assert results == []
    assert summary["n_live_intended"] == 0


def test_the_documented_reliability_variables_reach_the_settings_the_runner_builds(monkeypatch) -> None:
    """A documented AGENT_LLM_* knob must reach Settings: the runner builds Settings directly, not from the env."""
    from agent_service.config import ROLES, Settings

    monkeypatch.setattr(
        runner,
        "_merged_secrets",
        lambda: {
            "AGENT_LLM_USABLE_KEYS": "key-one,key-two",
            "AGENT_LLM_TPM": "7800",
            "AGENT_LLM_RPM": "900",
            "AGENT_LLM_MAX_WAIT_S": "90",
            "AGENT_LLM_MAX_ATTEMPTS": "3",
            "AGENT_LLM_RETRY_BASE_S": "20",
            "AGENT_LLM_MAX_CONCURRENCY": "1",
            "AGENT_LLM_BREAKER_FAILURES": "0",
        },
    )

    overrides, provider = runner.live_llm_overrides()
    settings = Settings(**overrides)

    assert provider == "groq(2_keys)"  # only the keys a preflight proved usable are in the rotation
    assert settings.llm_max_wait_s == 90.0
    assert settings.llm_max_concurrency == 1
    assert settings.llm_breaker_failures == 0
    assert settings.llm_retry_base_s == 20.0
    assert settings.llm_max_attempts == 3
    for role in ROLES:  # the same per-key budget for every role keeps the shared limiter consistent
        assert settings.role(role).tpm == 7800
        assert settings.role(role).rpm == 900
    assert overrides["llm_api_key"].get_secret_value() == "key-one,key-two"
    assert "key-one" not in provider and "key-two" not in provider  # a provider label never carries a key


def test_per_role_limits_from_the_environment_reach_the_settings(monkeypatch) -> None:
    from agent_service.config import Settings

    monkeypatch.setattr(
        runner,
        "_merged_secrets",
        lambda: {
            "GROQ_API_KEY": "sk-not-a-real-key",
            "AGENT_LLM_TPM_PLANNER": "8000",
            "AGENT_LLM_RPM_PLANNER": "30",
            "AGENT_LLM_TPM_READER": "4000",
        },
    )
    overrides, _ = runner.live_llm_overrides()
    assert overrides["roles"] == {"planner": {"tpm": 8000, "rpm": 30}, "reader": {"tpm": 4000}}
    settings = Settings(**overrides)
    assert settings.role("planner").tpm == 8000
    assert settings.role("reader").rpm is None  # a role with no rpm keeps the unset value, never a guess


def test_without_limit_variables_no_role_budget_is_invented(monkeypatch) -> None:
    from agent_service.config import Settings

    monkeypatch.setattr(
        runner, "_merged_secrets", lambda: {"GROQ_API_KEY": "sk-not-a-real-key", "AGENT_LLM_MODEL": "m"}
    )
    overrides, _ = runner.live_llm_overrides()
    assert "roles" not in overrides
    assert Settings(**overrides).llm_max_wait_s == 4.0


async def test_the_pause_between_cases_is_honoured(tmp_path: Path) -> None:
    """A fresh container per case hides the previous case's spend; the pause is the only lever between cases."""
    import time

    start = time.monotonic()
    await runner.run_catalog(
        catalog_paths=[runner.EVAL_DIR / "catalog.jsonl"],
        report_dir=tmp_path / "reports",
        harness_filter="agent_deterministic",
        live_llm=False,
        tmp_root=tmp_path / "tmp",
        only_ids={"JB-A-011", "JB-A-012"},
        pause_s=0.4,
    )
    assert time.monotonic() - start >= 0.4
