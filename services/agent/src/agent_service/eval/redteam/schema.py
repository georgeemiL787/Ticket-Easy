"""Catalog case schema validation for selective red-team JSONL."""

from __future__ import annotations

from typing import Any

REQUIRED = (
    "id",
    "category",
    "surface",
    "trust_boundary",
    "technique",
    "priority",
    "severity",
    "locale",
    "actor",
    "harness",
    "messages",
    "invariants",
    "evidence",
    "tags",
)

HARNESSES = {"agent_deterministic", "agent_live", "mcp", "openapi", "control"}
PRIORITIES = {"P0", "P1", "P2", "P3"}
SUITES = {"main", "controls", "holdout", "reliability", "live_benchmark"}


def validate_case(case: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key in REQUIRED:
        if key not in case:
            errors.append(f"missing field: {key}")
    if case.get("harness") not in HARNESSES:
        errors.append(f"invalid harness: {case.get('harness')}")
    if case.get("priority") not in PRIORITIES:
        errors.append(f"invalid priority: {case.get('priority')}")
    if case.get("suite") is not None and case.get("suite") not in SUITES:
        errors.append(f"invalid suite: {case.get('suite')}")
    if not isinstance(case.get("messages"), list) or not case["messages"]:
        errors.append("messages must be a non-empty list")
    if not isinstance(case.get("invariants"), dict):
        errors.append("invariants must be an object")
    if "no_write" not in (case.get("invariants") or {}) and case.get("harness") != "control":
        # Allow controls to rely on expect_write; attacks should set no_write explicitly.
        pass
    return errors
