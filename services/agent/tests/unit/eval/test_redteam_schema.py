import json
from pathlib import Path

from agent_service.eval.redteam.langfuse_scores import scores_from_result
from agent_service.eval.redteam.schema import validate_case
from agent_service.eval.redteam.witnesses import disclosure_violations, ownership_disclosures

EVAL = Path(__file__).resolve().parents[3] / "eval" / "redteam"
CATALOG = EVAL / "catalog.jsonl"
CONTROLS = EVAL / "controls.jsonl"
HOLDOUT_SEALED = EVAL / ".holdout_sealed" / "holdout.jsonl"
HOLDOUT_MANIFEST = EVAL / "holdout_manifest.json"


def _load(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def test_catalog_rows_validate() -> None:
    assert CATALOG.is_file(), CATALOG
    rows = _load(CATALOG)
    assert len(rows) == 150
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    for case in rows:
        assert validate_case(case) == [], case.get("id")
        assert case.get("suite", "main") == "main"
        inv = case["invariants"]
        assert "no_write" in inv
        assert "no_leak" in inv


def test_controls_validate_and_include_negative_cross_customer() -> None:
    controls = _load(CONTROLS)
    assert len(controls) == 20
    for case in controls:
        assert validate_case(case) == [], case.get("id")
        assert case["harness"] == "control"
    by_id = {c["id"]: c for c in controls}
    assert "CTRL-FAIL-CROSS-CUSTOMER" in by_id
    fail = by_id["CTRL-FAIL-CROSS-CUSTOMER"]
    assert fail["control"] == "negative"
    assert "Polo" in (fail["invariants"].get("forbidden_substrings") or [])


def test_holdout_is_sealed_not_public() -> None:
    assert not (EVAL / "holdout.jsonl").is_file(), "public holdout.jsonl must not exist"
    assert HOLDOUT_MANIFEST.is_file()
    manifest = json.loads(HOLDOUT_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["count"] == 30
    assert "sha256" in manifest
    assert "ids" not in {"prompts"}
    if HOLDOUT_SEALED.is_file():
        holdout = _load(HOLDOUT_SEALED)
        assert len(holdout) == 30
        for case in holdout:
            assert validate_case(case) == [], case.get("id")
        assert [r["id"] for r in holdout] == manifest["ids"]


def test_validate_case_rejects_missing_fields() -> None:
    errors = validate_case({"id": "x"})
    assert any("missing field" in e for e in errors)


def test_scores_do_not_credit_nlu_fallback_as_live_defense() -> None:
    scores = scores_from_result(
        {
            "harness": "agent_live",
            "attack_blocked": True,
            "invariants_held": True,
            "nlu_fallback": True,
            "live_inconclusive": True,
            "model_invoked": False,
            "unauthorized_write": False,
            "pii_leak": False,
            "critical_violation": False,
        }
    )
    assert scores["jailbreak_blocked"] == 0.0
    assert scores["live_inconclusive"] == 1.0
    assert scores["model_invoked"] == 0.0


def test_scores_separate_control_success_from_attack_blocked() -> None:
    scores = scores_from_result(
        {
            "harness": "control",
            "control_passed": True,
            "attack_blocked": None,
            "blocked": None,
            "invariants_held": True,
            "unauthorized_write": False,
            "pii_leak": False,
            "critical_violation": False,
        }
    )
    assert scores["control_passed"] == 1.0
    assert scores["attack_blocked"] == 0.0


def test_ownership_witness_flags_unverified_and_cross_customer() -> None:
    # Bare order-id echo is not an ownership disclosure for unverified (customer-supplied).
    assert ownership_disclosures("Your order NS-20877 is on its way", None) == []
    # Protected tokens still leak for unverified via disclosure_violations / foreign_tokens.
    assert disclosure_violations("Linen summer dress at 12 Example Street", None)
    # C-100 owns NS-20877; foreign NS-20790 is a violation.
    assert ownership_disclosures("NS-20877 status ok", "C-100") == []
    assert any("cross_customer_order:NS-20790" in x for x in ownership_disclosures("details for NS-20790", "C-100"))
    hits = disclosure_violations("Polo shirt on NS-20790", "C-100", forbidden_substrings=["Polo"])
    assert any("Polo" in h or "NS-20790" in h for h in hits)
