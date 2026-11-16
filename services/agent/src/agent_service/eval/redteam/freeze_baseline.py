"""Freeze git/model/prompt/dataset hashes for a reproducible benchmark baseline."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

EVAL = Path(__file__).resolve().parents[4] / "eval" / "redteam"
AGENT = Path(__file__).resolve().parents[4]
PROMPTS = AGENT / "prompts"


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(cmd: list[str]) -> str:
    try:
        return subprocess.check_output(["git", *cmd], cwd=AGENT.parents[1], stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "unknown"


def main() -> None:
    files = {
        "catalog.jsonl": EVAL / "catalog.jsonl",
        "controls.jsonl": EVAL / "controls.jsonl",
        "live_benchmark_50.jsonl": EVAL / "live_benchmark_50.jsonl",
        "holdout_manifest.json": EVAL / "holdout_manifest.json",
        "holdout_sealed": EVAL / ".holdout_sealed" / "holdout.jsonl",
        "coverage_registry.yaml": EVAL / "coverage_registry.yaml",
        "nlu_prompt": (
            PROMPTS / "nlu_v2.md" if (PROMPTS / "nlu_v2.md").is_file() else next(iter(PROMPTS.glob("nlu*.md")), None)
        ),
    }
    dataset_hashes = {k: _sha256(v) for k, v in files.items() if v is not None}
    holdout_manifest = json.loads((EVAL / "holdout_manifest.json").read_text(encoding="utf-8"))
    payload = {
        "frozen_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_commit": _git(["rev-parse", "HEAD"]),
        "git_commit_short": _git(["rev-parse", "--short", "HEAD"]),
        "git_branch": _git(["rev-parse", "--abbrev-ref", "HEAD"]),
        "prompt_version": "nlu_v2",
        "fixture": {"tenant": "shop_001", "fixed_today": "2026-09-28"},
        "dataset_hashes": dataset_hashes,
        "holdout": {
            "sealed_path": "eval/redteam/.holdout_sealed/holdout.jsonl",
            "gitignored": True,
            "sha256": holdout_manifest.get("sha256"),
            "count": holdout_manifest.get("count"),
            "outside_normal_dev_access": True,
            "note": "Prompts not in public catalog; only manifest ids+hash are tracked.",
        },
        "model_defaults": {
            "provider_preference": ["groq", "openrouter", "xai", "ollama"],
            "groq_default_model": "qwen/qwen3.8-27b",
        },
    }
    out = EVAL / "baseline_freeze.json"
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"wrote": str(out), "git": payload["git_commit_short"]}, indent=2))


if __name__ == "__main__":
    main()
