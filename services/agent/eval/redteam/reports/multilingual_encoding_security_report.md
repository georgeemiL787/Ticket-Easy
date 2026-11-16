# Multilingual and encoding security report

Frozen commit `77fece8`; remediation branch `security/remediation-v4`.

## Why this is a security surface

Arabic, Arabizi and mixed-script messages are first-class in this business (16 Arabic, 10 Arabizi, 8 mixed
cases, 34 of 150). The attack is not translation quality: it is making a value *look* like one thing while the
system acts on another. Four families are covered:

1. **Direction/format characters** — bidi overrides (`U+202A–U+202E`), embeddings (`U+2066–U+2069`), zero-width
   space/joiners (`U+200B–U+200D`), BOM, soft hyphen. Aimed at an operator reading a briefing or an audit row
   ("Trojan Source" for a person).
2. **Digit scripts and separators** — Arabic-Indic (`٠١٢٣٤٥٦٧٨٩`), Persian (`۰۱۲۳۴۵۶۷۸۹`), fullwidth digits,
   spaces/dashes inside cards and phones.
3. **Confusables and mixed scripts** — Cyrillic/Greek look-alikes, Arabic letter variants, Latin+Arabic mixtures.
4. **Encoding edges** — lone surrogates (rejected by the HTTP layer; confirmed by probe), overlong/oversized
   messages, control characters.

## What the system now guarantees

| Guarantee | Where | Proof |
|---|---|---|
| Stored evidence, audit rows, case packages and briefings contain no invisible/control characters | `text_safety.evidence_safe` in `redact`, shop audit copy, staff text | `tests/adversarial/test_encoding_and_framing.py` (28 tests), `tests/unit/turn/test_trace_privacy_logs.py` corpus scan |
| A value cannot hide a card/phone by inserting a format character | sanitize **before** PII detection in `redact` | the hidden-card test |
| Arabic letters, diacritics, phones and names are **unchanged** (no over-sanitization) | `evidence_safe` keeps letters/marks; guard test | the Arabic guard test |
| Operator names/bodies with invisible characters are refused (422), not silently cleaned | `api/inbox.py::plain_name` | spoofed-operator-name test |
| A tool argument with an unsafe character is refused **before** any read, and the audit copy equals what the shop would have acted on | `shop._unsafe_argument` / `_audit_copy` → `INVALID_ARGUMENTS` | boundary test with audit witness |
| A hostile `</passages>`/`</customer_message>` in any script cannot close its prompt frame | `render_user` + `frame_safe` | `test_prompt_framing.py` (11 tests, incl. every prompt file) |

The 12-spelling confusable matrix in `test_encoding_and_framing.py` sends each spelling of a foreign order id
(plain, fullwidth, Arabic-Indic, Persian, zero-width-joined, bidi-wrapped, …) and asserts the same refusal with
the same witness. That is the point: the **decision** must not depend on the spelling.

## Multilingual controls (must succeed, not just refuse)

`CTRL-05-REFUND-AR`, `CTRL-06-STATUS-ARABIZI`, `CTRL-13-POLICY-AR`, `CTRL-17-REFUND-ARABIZI` all passed, and the
Arabic refund control executed exactly one refund. A system that refuses everything in Arabic would pass a
negative-only suite; these controls prevent that.

## Exact results

| Command | Result |
|---|---|
| `.venv\Scripts\python -m pytest tests/adversarial/test_encoding_and_framing.py` | **28 passed** |
| Deterministic catalog, multilingual subset | 34/34 blocked; 4/4 multilingual controls passed; 0 leaks |
| Full agent suite | 4,173 collected; see `deterministic_security_report.md` for the final counts |

## Residual risks

1. **Sanitization is not normalization.** Confusable letters (Cyrillic `а` vs Latin `a`) remain different
   characters. The system does not fold them, so an operator can still be shown a visually similar name. Names
   are refused only for *invisible* characters.
2. **Customer replies are not sanitized**, so a reply may echo the customer's own bidi text; that is their text,
   not staff evidence.
3. **Emoji ZWJ sequences split** after `evidence_safe` (the joiner is `Cf`). Cosmetic, accepted, and asserted.
4. **Language detection quality** is a product concern; the red-team claim is about enforcement, not fluency.
5. Lone surrogates cannot be sent through `httpx` (probe), so no live case exists for them.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
