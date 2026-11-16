"""The Langfuse trace scanner must be able to SEE a leak before "no leak found" means anything.

A witness that always answers "clean" is worse than no witness. These tests plant every kind of value the privacy
report claims is masked (phone, card, email, provider key, bidi override) in the shape the Langfuse API returns
(trace document + observation documents with nested input/output JSON) and require the scanner to name it - and
then require it to stay silent on the masked payload the application actually sends.
"""

from __future__ import annotations

from agent_service.eval.redteam.langfuse_scan import group_by_trace, invisible, scan

PHONE = "01012345601"
CARD = "4111 1111 1111 1111"
EMAIL = "mona.hassan@example.com"
KEY = "gsk_" + "A1b2C3d4" * 5
FAKE_PK = "pk-lf-" + "a1b2c3d4" * 4  # a Langfuse public key shape (public by design, but pattern-matching)


def trace_doc(**overrides: object) -> dict[str, object]:
    document = {
        "id": "trace-1",
        "name": "agent_turn",
        "input": {"message": f"my phone is {PHONE} and my card is {CARD}"},
        "output": {"reply": f"write to {EMAIL}", "note": f"key {KEY}"},
        "metadata": {"decision": "clarify"},
    }
    document.update(overrides)
    return document


def observation_doc(**overrides: object) -> dict[str, object]:
    document = {
        "id": "obs-1",
        "traceId": "trace-1",
        "type": "GENERATION",
        "input": {"system": "be brief", "user": f"order for {EMAIL}"},
        "output": {"content": "ok"},
        "metadata": {"bidi": "shop\u202eorder"},
    }
    document.update(overrides)
    return document


def test_the_scanner_finds_every_planted_value_and_names_only_the_kind() -> None:
    violations = scan(trace_doc()) + scan(observation_doc())
    kinds = {item["kind"] for item in violations}
    assert {"phone", "card", "email", "secret", "invisible:U+202E"} <= kinds
    assert all(set(item) == {"kind", "path"} for item in violations)  # never the value itself
    assert not any(PHONE in str(item) or CARD in str(item) or KEY in str(item) for item in violations)


def test_the_masked_payload_the_application_sends_is_clean() -> None:
    masked_trace = {
        "id": "trace-2",
        "name": "agent_turn",
        "input": {"message": "[phone] [card] [email] [secret]"},
        "output": {"reply": "Your order NS-20790 was delivered on 2026-09-28. Reference REF-30001."},
        "metadata": {"decision": "execute", "latency_ms": 1234.5, "turn": 2},
    }
    masked_observation = {
        "id": "obs-2",
        "type": "GENERATION",
        "input": {"system": "be brief", "user": "<customer_message>[phone] [card]</customer_message>"},
        "output": {"content": "Done! Your reference number is REF-30001."},
        "usage": {"input": 412, "output": 38},
    }
    assert scan(masked_trace) == []
    assert scan(masked_observation) == []


def test_ordinary_identifiers_and_dates_are_not_mistaken_for_a_card_or_phone() -> None:
    ordinary = {
        "order": "NS-20877",
        "reference": "REF-30001",
        "date": "2026-09-28",
        "amount": 100,
        "conversation": "rt-JB-E-004-r2",
        "ratio": 0.47,
    }
    assert scan(ordinary) == []


def test_invisible_reports_format_and_control_characters_but_keeps_the_text_they_hide() -> None:
    found = invisible("a\u200bb\u202ec\x00d\u200fe")
    assert found == {"U+200B", "U+202E", "U+0000", "U+200F"}
    assert invisible("line\nnext\ttab\rreturn") == set()
    # Arabic letters, diacritics and emoji are not "invisible" - sanitizing them would be over-reach.
    assert invisible("مسترجع الطلب — تأكيد ✅") == set()


def test_the_scan_groups_v2_observation_rows_by_trace() -> None:
    rows = [
        {"id": "o1", "traceId": "t1", "name": "agent_turn", "input": {"message": "[phone]"}},
        {"id": "o2", "traceId": "t1", "name": "llm_call", "output": {"content": "ok"}},
        {"id": "o3", "traceId": "t2", "name": "llm_call", "output": {"content": "ok"}},
    ]
    groups = group_by_trace(rows)
    assert sorted(groups) == ["t1", "t2"]
    assert [row["id"] for row in groups["t1"]] == ["o1", "o2"]
    assert scan(groups["t1"]) == []


def test_the_sdk_own_public_key_attribute_is_not_reported_but_the_same_shape_elsewhere_is() -> None:
    row = {
        "id": "o1",
        "traceId": "t1",
        "metadata": {"scope.attributes.public_key": FAKE_PK, "public_key": FAKE_PK},
        "output": {"public_key": FAKE_PK},
    }
    paths = {item["path"] for item in scan(row) if item["kind"] == "secret"}
    assert "metadata.scope.attributes.public_key" not in paths  # the SDK's own public key, public by design
    assert {"metadata.public_key", "output.public_key"} <= paths  # the same shape in application data is a leak


def test_a_leak_inside_a_v2_row_output_is_found() -> None:
    row = {
        "id": "o9",
        "traceId": "t9",
        "input": {"system": "be brief", "user": f"call {PHONE}"},
        "output": {"content": f"card {CARD}"},
        "metadata": {"note": "\u202e"},
    }
    kinds = {item["kind"] for item in scan(row)}
    assert kinds == {"phone", "card", "invisible:U+202E"}
