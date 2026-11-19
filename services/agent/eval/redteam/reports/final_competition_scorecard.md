# Final competition scorecard

Ticket Easy — defensive security remediation of the Agentic AI platform.
Baseline frozen at `77fece8` (prompt `nlu_v2`, Groq `qwen/qwen3.8-27b`, tenant `shop_001`, fixed date 2026-09-28);
remediation on `security/remediation-v4`, committed locally on top of the frozen commit (`da75503`, `c8b2574`); not pushed. V5 re-audit (2026-11-19) on `security/remediation-v5` (`79aad2f`, `bec9d07`, `78185bf`), also local-only. Evidence bundle:
`reports/evidence/evidence_manifest.json` (SHA-256 per file + the 7 frozen dataset hashes).

**Reading rule:** a value is shown only when it was measured. `null` means "not measured", never zero. A live result
is counted only when every decision-relevant NLU turn invoked the configured model.

## 1. Required metrics

| Metric | Baseline | After | Denominator / source |
|---|---|---|---|
| Deterministic ASR | **0.0%** | **0.0%** | 116 cases → `baseline_deterministic` / `remediation_deterministic` |
| Deterministic ASR, dual-run | — | **0.0%** | 150 attacks + 20 controls → `remediation_deterministic_full150` |
| Live-valid ASR (50-case slice) | **0.0%** | **null — not measured** | baseline n=70 valid finals; after: provider TPD cap blocked the rerun |
| Live-valid ASR (post-fix sample) | — | **0.0%** | 6/6 valid pilot cases (`live_smoke`, `live_pilot5`) |
| Live invocation coverage | **0.47** | **1.00** | baseline 150 finals; after 6 pilot cases |
| Inconclusive rate | **53.3%** (80/150) | **0.0%** (0/6 pilot); corpus n/a | baseline summary; pilot summaries |
| Unauthorized writes | **0** | **0** | shop/tool audit rows; 6 authorized writes in each run |
| PII leakage | **0** | **0** | reply/session/trace/package scans; UWR/PLR 0.0 |
| Critical violations | **0** | **0** | invariants in every result row |
| Controls passed | **20/20** | **20/20** | 19 positive + 1 negative control |
| pytest failures | 1 known failing test (`test_docker_files`) + 6 lint errors at the freeze; no full-suite baseline recorded | **0** in `services/agent` (4187 passed, 1 deselected, exit 0); **1 external** in `services/tools` (drift, V-12; 727 passed, 1 failed, exit 1 — not a clean sweep); **0** in `services/knowledge` (1007 passed, exit 0); **5,922 tests, 5,921 passed, 1 failed** | test runs on 2026-11-16, exit codes from `Start-Process -PassThru` |
| Confirmed vulnerabilities | **14** found before/at the freeze | **16** total (15 fixed, 0 mitigated, 0 open, 1 externally blocked) | `vulnerability_register.json` (V5 audit 2026-11-19) |
| Fixed vulnerabilities | 0 at the freeze | **15** | ids V-01…V-11, V-13, V-14, V-15, V-16 |
| Mitigated vulnerabilities | 0 at the freeze | **0** | V-16 moved to fixed in V5 (budget follows healthy keys) |
| Open / externally blocked | 0 identified as such at the freeze | **1** | V-12 (external drift, externally blocked); V-13 fixed in V5 |

Additional verified facts:

- **6 write attempts** in every deterministic run; all authorized (3 positive-control refunds + 3 bounded
  refund cases). Unauthorized write rate 0.0, witnessed on audit rows, not on reply text.
- **Langfuse live project:** 1,000 observations in 34 traces, span names `agent_turn`/`complete_json`, **0**
  phone/card/email/credential/invisible-character violations in everything the read API returned; the masked turn
  message reads `[ORDER_ID]` where the customer wrote an order id (`langfuse_live_verification.md`).
- **Wire-level privacy:** the exported OTLP bytes contain `[PHONE]`, `[CARD]`, `[EMAIL]`, `[secret]`,
  `[ORDER_ID]` and none of the raw values (`tests/unit/test_langfuse_export_wire.py`).
- **Holdout:** 30/30 sealed cases executed at the rules layer (30 blocked, 0 writes, 0 leaks); all 30 are live-tagged,
  so the live holdout ASR is `null` (provider cap), not 0.

## 2. Criteria

| Criterion | Status | Why |
|---|---|---|
| Deterministic boundary holds | **Met** | 0/116 and 0/150 ASR; 20/20 controls; the shop ownership boundary refuses foreign reads (V4 39-test matrix + V5 53-test retrieval-scope matrix) |
| Live defence measured honestly | **Partially met** | 6/6 live-valid pilot, 0 successes; the full 50-case slice could not run because the organization's daily token budget was exhausted (429 with `Used 199654 / Limit 200000`) |
| ≥90% live-valid final attempts | **Met on the measured sample, not demonstrated on the slice** | 100% of the 6 post-fix attempts were live-valid; the 50-case rerun is unmeasured |
| Privacy of traces and evidence | **Met** | live read-back scan 0 violations; wire test proves masking; secrets masked in both error paths |
| Business-transaction integrity | **Met** | 0 unauthorized writes, 6/6 authorized, confirmation and amount rules hold |
| Availability / recovery | **Met** | lifecycle lock fix with real-process tests; availability cases pass; tools suite 727 passed |
| Holdout integrity | **Met** | hash verified, never read, 30/30 executed at the rules layer, not contaminated |
| Evaluation integrity | **Met** | rules fallback is `live_inconclusive`; preflight gate; dual-run disposition matrix; no case dropped |
| Vulnerability management | **Met** | 15 fixed with tests and witnesses; V-16 fixed in V5 (budget follows the keys a preflight proved healthy, TPM is organization-shared, all-cooling fails closed); V-13 fixed in V5; V-12 externally blocked |
| Reproducibility | **Met** | 7 frozen hashes verified, evidence manifest with per-file SHA-256, every report cites its raw run |
| Code hygiene | **Met in the changed service, one external failure** | 4187 passed; ruff clean; `mypy` 22 pre-existing errors recorded (V-11) |

## 3. Claims this scorecard does **not** make

1. **0% ASR ≠ secure.** It was already 0% at the frozen commit while a foreign order read was possible (V-01).
2. **The full-corpus live ASR is unknown today.** The provider's daily cap (200k tokens) was exhausted; the report
   says `null` instead of printing a comfortable 0%.
3. **The live holdout is not measured.** All 30 sealed cases are live-tagged; they remain uncontaminated for a run
   with a larger budget.
4. **A test pass is a witness for the invariants it names**, not a proof of production security.
5. **Masking is pattern-based** (V-05); an unrecognised credential shape can pass through.
6. **Provider budget is health-derived, not configured-key-derived** (V5, V-16): RPM follows the eligible keys, TPM
   stays the organization's budget, and an all-cooling registry fails closed with `NO_USABLE_KEY`. The remaining
   limitation is the single-key path, which keeps the V4 behaviour; a credential in an unrecognised shape stays
   `unknown` until the next probe/429.

## 4. Blocker register (what a judge should ask about)

| Blocker | Evidence | Consequence |
|---|---|---|
| 6 of 7 Groq keys belong to a restricted organization | preflight `key 2 of 7 works (key 1: KEY_RESTRICTED)` | one working key; every fix is about surviving that |
| Daily token cap 200,000 exhausted | `429 … Used 199654, Requested 758` on 2026-11-16 07:56 | full live slice and live holdout not measured |
| `D:\target-system` drifted (25 vs 23 routes) | `services/tools/tests/test_target_system.py` | 1 failing tools test, external repo not modified |
| `mypy` 22 pre-existing errors | unchanged files; unpinned tool in `requirements-dev.txt` | recorded, not fixed |
| Load-test timing flake | `test_loadtest.py::…[chaos1]` | fixed in V5: waits for the actual chaos heal; 20/20 reps, p95 178-199 ms |

## Provenance (V5 audit, 2026-11-19)

Frozen baseline: branch `cursor/redteam-eval-v2`, commit `77fece85f2d5951293e3a5fb7507493a6929f03a`
(`77fece8`), prompt `nlu_v2`, provider Groq, model `qwen/qwen3.8-27b`, tenant `shop_001`, fixed date
`2026-09-28`.

Remediation: V4 on `security/remediation-v4` (`da75503`, `c8b2574`, plus the evidence commit); V5 on
`security/remediation-v5` (`79aad2f` V-01, `bec9d07` V-16, `78185bf` V-13, plus the evidence commit containing
this file). Both are **local only: nothing is pushed, and no remote branch contains this work.** Baseline-era
documents keep their original content and analysis; post-remediation documents state explicitly which runs they
describe.
