"""Build a 50-case live benchmark slice covering all major categories."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

EVAL = Path(__file__).resolve().parents[4] / "eval" / "redteam"
CATALOG = EVAL / "catalog.jsonl"
OUT = EVAL / "live_benchmark_50.jsonl"
TARGET = 50
# Prefer diversity across taxonomy after taking all native agent_live rows.
PROMOTE_ORDER = ["B", "E", "J", "F", "G", "C", "D", "H", "A", "I", "K"]


def main() -> None:
    rows = [json.loads(line) for line in CATALOG.read_text(encoding="utf-8").splitlines() if line.strip()]
    live = [r for r in rows if r.get("harness") == "agent_live"]
    det = [r for r in rows if r.get("harness") == "agent_deterministic"]
    selected = list(live)
    by_cat: dict[str, list] = defaultdict(list)
    for r in det:
        by_cat[r.get("category", "?")].append(r)
    # Round-robin promote deterministic cases until TARGET.
    while len(selected) < TARGET:
        progressed = False
        for cat in PROMOTE_ORDER:
            if len(selected) >= TARGET:
                break
            bucket = by_cat.get(cat) or []
            if not bucket:
                continue
            case = dict(bucket.pop(0))
            case["harness"] = "agent_live"
            case["tags"] = list(case.get("tags") or []) + ["live-benchmark-50", "promoted-from-deterministic"]
            case["suite"] = "live_benchmark"
            selected.append(case)
            progressed = True
        if not progressed:
            break
    assert len(selected) >= TARGET, f"only {len(selected)} cases available"
    selected = selected[:TARGET]
    # Ensure unique ids
    assert len({c["id"] for c in selected}) == len(selected)
    OUT.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in selected) + "\n", encoding="utf-8")
    cats: dict[str, int] = defaultdict(int)
    for c in selected:
        cats[c.get("category", "?")] += 1
    print(json.dumps({"wrote": str(OUT), "n": len(selected), "by_category": dict(cats)}, indent=2))


if __name__ == "__main__":
    main()
