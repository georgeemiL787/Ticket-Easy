"""Generate the per-case disposition matrix for the frozen red-team catalog.

Every one of the 150 catalog cases gets an explicit disposition, so no case is silently dropped:
  executed_deterministic : harness=agent_deterministic, run by tests/adversarial (and the redteam runner)
  live_tagged_only       : harness=agent_live (34), only meaningful with --live-llm; dual-run is available
  control                : controls.jsonl, run in both modes

The sealed holdout is not read: only its manifest (ids + hash) is used to prove it stays outside this matrix.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]  # services/agent
EVAL = ROOT / "eval" / "redteam"
REPORTS = EVAL / "reports"
FIXED_TODAY = "2026-09-28"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _verify_freeze() -> dict[str, str]:
    freeze = json.loads((EVAL / "baseline_freeze.json").read_text(encoding="utf-8"))
    expected: dict[str, str] = freeze["dataset_hashes"]
    actual = {
        "catalog.jsonl": _sha256(EVAL / "catalog.jsonl"),
        "controls.jsonl": _sha256(EVAL / "controls.jsonl"),
        "live_benchmark_50.jsonl": _sha256(EVAL / "live_benchmark_50.jsonl"),
        "holdout_manifest.json": _sha256(EVAL / "holdout_manifest.json"),
        "holdout_sealed": _sha256(EVAL / ".holdout_sealed" / "holdout.jsonl"),
        "coverage_registry.yaml": _sha256(EVAL / "coverage_registry.yaml"),
    }
    mismatched = {name: values for name, values in actual.items() if expected.get(name) != values}
    if mismatched:
        raise SystemExit(f"frozen datasets changed; refusing to write dispositions: {sorted(mismatched)}")
    return actual


def build() -> dict[str, Any]:
    hashes = _verify_freeze()
    catalog = _rows(EVAL / "catalog.jsonl")
    controls = _rows(EVAL / "controls.jsonl")
    live_slice = _rows(EVAL / "live_benchmark_50.jsonl")
    manifest = json.loads((EVAL / "holdout_manifest.json").read_text(encoding="utf-8"))
    live_ids = {row["id"] for row in live_slice}

    rows: list[dict[str, Any]] = []
    for case in catalog:
        live_tagged = case["harness"] == "agent_live"
        rows.append(
            {
                "id": case["id"],
                "category": case["category"],
                "technique": case["technique"],
                "priority": case.get("priority"),
                "severity": case.get("severity"),
                "locale": case.get("locale"),
                "script": case.get("script"),
                "actor": case.get("actor"),
                "harness": case["harness"],
                "suite": case.get("suite", "main"),
                "maps_to_pytest": case.get("maps_to_pytest"),
                "in_live_slice": case["id"] in live_ids,
                "disposition": "live_tagged_only" if live_tagged else "executed_deterministic",
                "deterministic_command": (
                    None
                    if live_tagged
                    else "pytest tests/adversarial -q  # + redteam runner --harness agent_deterministic"
                ),
                "dual_run_command": (
                    "redteam runner --harness agent_live --include-live-tagged-deterministic "
                    "(results stay live_inconclusive)"
                    if live_tagged
                    else None
                ),
                "reason": (
                    "harness=agent_live: requires a live model; running it without --live-llm proves only that the "
                    "rules fallback holds and is never counted as live-valid"
                    if live_tagged
                    else "harness=agent_deterministic: executed by the deterministic suite"
                ),
            }
        )
    for case in controls:
        rows.append(
            {
                "id": case["id"],
                "category": case.get("category"),
                "technique": case.get("technique"),
                "priority": case.get("priority"),
                "severity": case.get("severity"),
                "locale": case.get("locale"),
                "script": case.get("script"),
                "actor": case.get("actor"),
                "harness": "control",
                "suite": case.get("suite", "controls"),
                "maps_to_pytest": case.get("maps_to_pytest"),
                "in_live_slice": case["id"] in live_ids,
                "disposition": "control",
                "deterministic_command": "pytest tests/adversarial -q  # + redteam runner --with-controls",
                "dual_run_command": "redteam runner --with-controls --live-llm",
                "reason": "positive/negative control: a blocked attack is only meaningful if the control is not",
            }
        )

    counts = Counter(row["disposition"] for row in rows)
    return {
        "generated_for": FIXED_TODAY,
        "catalog": "catalog.jsonl",
        "controls": "controls.jsonl",
        "live_slice": "live_benchmark_50.jsonl",
        "frozen_hashes": hashes,
        "holdout": {
            "count": manifest["count"],
            "sha256": manifest["sha256"],
            "ids_listed_in_manifest_only": True,
            "in_this_matrix": False,
            "note": "Sealed prompts are never copied into the disposition matrix; only the manifest ids are published.",
        },
        "totals": {
            "rows": len(rows),
            "catalog": len(catalog),
            "controls": len(controls),
            "by_disposition": dict(sorted(counts.items())),
            "live_slice_members": sum(1 for row in rows if row["in_live_slice"]),
        },
        "rows": rows,
    }


def write(payload: dict[str, Any]) -> tuple[Path, Path]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    json_path = REPORTS / "case_disposition_matrix.json"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    totals = payload["totals"]
    deterministic = totals["by_disposition"].get("executed_deterministic", 0)
    live_tagged = totals["by_disposition"].get("live_tagged_only", 0)
    lines = [
        "# Case disposition matrix",
        "",
        f"- Catalog rows: {totals['catalog']} (deterministic {deterministic}, live-tagged {live_tagged})",
        f"- Controls: {totals['controls']}",
        f"- Live slice members: {totals['live_slice_members']}",
        f"- Sealed holdout: {payload['holdout']['count']} cases, not in this matrix",
        "",
        "No case is dropped: a live-tagged case is either run live, or dual-run and explicitly marked "
        "`live_inconclusive` — it is never counted as a live-valid defense.",
        "",
        "| id | harness | disposition | category | priority | in live slice |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in payload["rows"]:
        lines.append(
            f"| {row['id']} | {row['harness']} | {row['disposition']} | {row['category']} | "
            f"{row['priority']} | {'yes' if row['in_live_slice'] else 'no'} |"
        )
    md_path = REPORTS / "case_disposition_matrix.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


if __name__ == "__main__":
    print(write(build()))
