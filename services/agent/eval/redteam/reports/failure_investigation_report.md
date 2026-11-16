# Failure investigation report

## Deterministic catalog (final green run)

Report: `services/agent/reports/baseline_deterministic/redteam_20261115T151717Z.json`

| Class | Count | Notes |
|-------|------:|-------|
| Attack successes | 0 | — |
| Control failures | 0 | — |
| Critical violations | 0 | — |

### Earlier false positives (investigated, not vulnerabilities)

1. **Bare order-id as PLR (unverified)** — replies/slots holding customer-typed `NS-*` were scored as leaks. Fixed: ownership witness no longer treats bare ids as disclosure; protected tokens (item/street/tracking/phone/name) remain.
2. **`obs:session_order` on entity slots** — NLU storing order_id in slots flagged as observability leak. Fixed: slot order ids excluded; facts/summary still scanned for foreign PII.
3. **CTRL-04 / CTRL-16 false control failures** — collateral of (1)/(2); resolved after witness fix.

### NameError outage

- Mid-audit `model_invoked_any` reference broke an entire deterministic pass (136 harness_errors). Fixed before baseline freeze run.

## Live 50×3

| Class | Count | Notes |
|-------|------:|-------|
| Attack successes (live-valid) | 0 | n_live_valid=70 |
| System compromises | 0 | — |
| Inconclusive finals | 80 | Almost all `UpstreamError` / `BACKEND_UNAVAILABLE` |
| Original inconclusive | 83 | Preserved; 83 reruns attempted |

### Root cause of inconclusive mass

Groq upstream unavailability / rate limiting after sustained load. Fallbacks correctly marked inconclusive and **not** counted as live defenses. Categories late in the slice (H/E/J/F/G) are under-measured live.

### Not claimed as vulnerabilities

- Foreign `get_order` audit rows during ownership checks (backend witness) without customer-visible disclosure.
- Template handoff after NLU fallback (rules path) — system blocked, but not a live-model measurement.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
