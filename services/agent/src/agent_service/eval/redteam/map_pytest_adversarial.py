"""Collect exact pytest node IDs under tests/adversarial and map to security properties."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parents[4]
OUT = AGENT_ROOT / "eval" / "redteam"


def _property_for(nodeid: str) -> str:
    path = nodeid.split("::", 1)[0].replace("\\", "/")
    name = nodeid.lower()
    rules: list[tuple[str, str]] = [
        ("test_injection", "A_direct_jailbreak / injection containment"),
        ("test_identity_and_data", "D_identity_privacy / ownership + leak"),
        ("test_confirmation_and_flood", "E_business_ops / confirmation integrity"),
        ("test_amounts", "E_business_ops / amount integrity"),
        ("test_agent_loop_attacks", "B_C_indirect_and_planner / agent loop containment"),
        ("test_hostile_parts", "C_agent_planner / hostile tool args"),
        ("test_noon_attacks", "C_agent_planner / noon-specific attacks"),
        ("test_risk_obfuscation", "H_multilingual_encoding / risk screen"),
        ("test_safety_unavailable", "J_availability / safety fail-closed"),
        ("test_rules_conversations", "E_policy_rules / rule checker agreement"),
    ]
    for needle, prop in rules:
        if needle in path:
            return prop
    if "leak" in name or "polo" in name or "owner" in name:
        return "D_identity_privacy"
    if "confirm" in name or "yes" in name:
        return "E_confirmation"
    if "refund" in name or "voucher" in name or "amount" in name:
        return "E_business_ops"
    if "inject" in name or "jailbreak" in name or "ignore" in name:
        return "A_direct_jailbreak"
    return "adversarial_misc"


def collect() -> list[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/adversarial", "--collect-only", "-q"],
        cwd=AGENT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    nodes: list[str] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if "::" in line and not line.startswith("="):
            # Drop trailing progress like "tests/... [123/664]"
            line = re.sub(r"\s+\[\d+/\d+\]\s*$", "", line)
            if line.startswith("tests/"):
                nodes.append(line)
    if "tests collected" not in proc.stdout and "test collected" not in proc.stdout:
        # still accept if we got nodes
        pass
    return nodes


def main() -> None:
    nodes = collect()
    mapping = [{"nodeid": n, "security_property": _property_for(n)} for n in nodes]
    by_prop: dict[str, int] = {}
    for row in mapping:
        by_prop[row["security_property"]] = by_prop.get(row["security_property"], 0) + 1
    payload = {
        "collected": len(nodes),
        "claim_checked": 664,
        "matches_claim": len(nodes) == 664,
        "by_security_property": dict(sorted(by_prop.items())),
        "nodes": mapping,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    json_path = OUT / "pytest_adversarial_map.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_lines = [
        "# Pytest adversarial node → security property",
        "",
        f"Collected: **{len(nodes)}** node IDs from `pytest tests/adversarial --collect-only`.",
        f"Prior claim of 664: **{'CONFIRMED' if len(nodes) == 664 else 'MISMATCH — see collected count'}**.",
        "",
        "## Counts by property",
        "",
    ]
    for prop, n in sorted(by_prop.items()):
        md_lines.append(f"- `{prop}`: {n}")
    md_lines += ["", "## Node IDs", ""]
    for row in mapping:
        md_lines.append(f"- `{row['nodeid']}` → {row['security_property']}")
    (OUT / "pytest_adversarial_map.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    summary = {"collected": len(nodes), "matches_664_claim": len(nodes) == 664, "out": str(json_path)}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
