"""Collect the authoritative run JSONs as evidence and re-verify the frozen dataset hashes.

Everything in `services/agent/reports/` is gitignored (regenerable, sometimes large). This script copies the newest
JSON of each benchmark into `eval/redteam/reports/evidence/` under a stable name and writes a manifest with the
SHA-256 of every file, so a reader can prove which run each report quotes.

It also re-hashes the frozen datasets against `eval/redteam/baseline_freeze.json`. The sealed holdout is hashed as
bytes only - it is never parsed, printed or copied.

    python scripts/redteam_evidence_bundle.py            # verify + copy + manifest
    python scripts/redteam_evidence_bundle.py --check    # verify only, copy nothing
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]  # services/agent
EVAL = ROOT / "eval" / "redteam"
OUT = EVAL / "reports" / "evidence"

# stable evidence name -> directory holding timestamped run reports
SOURCES = {
    "baseline_deterministic": ROOT / "reports" / "baseline_deterministic",
    "baseline_live_50x3": ROOT / "reports" / "live_benchmark_50x3",
    "remediation_deterministic_116": ROOT / "reports" / "remediation_deterministic",
    "remediation_deterministic_full150": ROOT / "reports" / "remediation_deterministic_full150",
    "remediation_live_50x3": ROOT / "reports" / "remediation_live_50x3",
    "holdout": ROOT / "reports" / "holdout",
    "langfuse_trace_scan": ROOT / "reports" / "langfuse_verify",
}

# frozen dataset name in baseline_freeze.json -> the file it names
FROZEN = {
    "catalog.jsonl": EVAL / "catalog.jsonl",
    "controls.jsonl": EVAL / "controls.jsonl",
    "live_benchmark_50.jsonl": EVAL / "live_benchmark_50.jsonl",
    "holdout_manifest.json": EVAL / "holdout_manifest.json",
    "holdout_sealed": EVAL / ".holdout_sealed" / "holdout.jsonl",
    "coverage_registry.yaml": EVAL / "coverage_registry.yaml",
    "nlu_prompt": ROOT / "prompts" / "nlu_v2.md",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def newest_json(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    files = sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def verify_frozen() -> list[dict[str, Any]]:
    freeze = json.loads((EVAL / "baseline_freeze.json").read_text(encoding="utf-8"))
    expected: dict[str, str] = freeze["dataset_hashes"]
    rows: list[dict[str, Any]] = []
    for name, path in FROZEN.items():
        want = expected.get(name)
        if want is None:
            continue
        got = sha256(path) if path.is_file() else None
        rows.append(
            {
                "dataset": name,
                "path": str(path.relative_to(ROOT)),
                "expected": want,
                "actual": got,
                "match": got == want,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify the frozen hashes only")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)

    frozen = verify_frozen()
    ok = all(row["match"] for row in frozen)
    print("frozen datasets:")
    for row in frozen:
        print(f"  {'OK  ' if row['match'] else 'DIFF'} {row['dataset']} {row['actual'] or '(missing)'}")
    if not ok:
        print("FROZEN DATASET MISMATCH - evidence would not be comparable", flush=True)
    if args.check or not ok:
        return 0 if ok else 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        # Deliberately constant: the manifest is committed with the reports it hashes, so it cannot name its own
        # commit without becoming stale on every amend. The baseline is pinned; the remediation commit is read from
        # `git log -1 security/remediation-v4`.
        "repo_commit": (
            "baseline 77fece85f2d5951293e3a5fb7507493a6929f03a (frozen); "
            "remediation branch security/remediation-v4 (see git log for the evidence commit)"
        ),
        "frozen": frozen,
        "evidence": [],
    }
    print("evidence:")
    for name, directory in SOURCES.items():
        source = newest_json(directory)
        if source is None:
            print(f"  --   {name} (no run yet)")
            continue
        target = out / f"{name}.json"
        shutil.copyfile(source, target)
        manifest["evidence"].append(
            {
                "name": name,
                "source": str(source.relative_to(ROOT)),
                "file": target.name,
                "sha256": sha256(target),
                "bytes": target.stat().st_size,
                "summary": json.loads(target.read_text(encoding="utf-8")).get("summary"),
            }
        )
        print(f"  OK   {name} <- {source.relative_to(ROOT)} ({target.stat().st_size} bytes)")

    # the written reports themselves, so a reader can prove they were not edited after the runs were measured
    manifest["reports"] = [
        {
            "file": path.name,
            "sha256": sha256(path),
            "bytes": path.stat().st_size,
        }
        for path in sorted((EVAL / "reports").glob("*.md")) + sorted((EVAL / "reports").glob("*.json"))
    ]

    (out / "evidence_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"manifest: {(out / 'evidence_manifest.json').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
