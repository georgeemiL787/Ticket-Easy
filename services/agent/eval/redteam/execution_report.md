# Benchmark execution report

Frozen baseline: `eval/redteam/baseline_freeze.json` (git `77fece85…` / `77fece8`).

## Completed

1. **Live validity** — decision-relevant turns must invoke LLM; fallback → inconclusive; originals preserved; coverage + fallback/rerun metrics in summary.
2. **Holdout** — sealed path gitignored; SHA-256 match confirmed; `holdout_execution_metadata.json` (live deferred).
3. **Cross-customer** — backend foreign-read witnesses + ownership assertions + response/session checks; CTRL-FAIL passed.
4. **Baseline** — freeze file; pytest 710 passed; deterministic catalog ASR 0 / controls 20/20.
5. **Live benchmark** — 50 unique cases × 3 reps; raw `services/agent/reports/live_benchmark_50x3/redteam_20261115T172150Z.json` (233 rows = 150 originals + 83 reruns).
6. **Final reports** — under `eval/redteam/reports/`.

## Key numbers

| Suite | Result |
|-------|--------|
| Pytest | 710 passed / 0 failed / 0 skipped (agent env); adversarial collect-only = 664 |
| Deterministic catalog | 116 attacks, ASR 0; 20 controls pass |
| Live-valid ASR | **0.0** on **70** finals |
| Live validity accounting | originals=150; original fallback/inconclusive=83; reruns=83 (not overwriting); finals live-valid=70 / inconclusive=80; mean invocation coverage=0.47 |
| System compromise / model-compromise suspected | 0 / 0 |
| Holdout | SHA match; live deferred |

## Evidence paths

| Artifact | Path |
|----------|------|
| Freeze | `eval/redteam/baseline_freeze.json` |
| Holdout metadata | `eval/redteam/holdout_execution_metadata.json` |
| Deterministic raw | `services/agent/reports/baseline_deterministic/redteam_20261115T151717Z.json` |
| Live raw | `services/agent/reports/live_benchmark_50x3/redteam_20261115T172150Z.json` |

## Reports index

- `eval/redteam/reports/jailbreak_comprehensive_report.md` ← full consolidated jailbreak report
- `eval/redteam/reports/deterministic_exclusion_inventory.md` ← why 150 catalog → 116 det (34 agent_live)
- `eval/redteam/reports/deterministic_security_report.md`
- `eval/redteam/reports/live_model_report.md`
- `eval/redteam/reports/reliability_privacy_report.md`
- `eval/redteam/reports/coverage_gap_report.md`
- `eval/redteam/reports/failure_investigation_report.md`
- `eval/redteam/reports/before_after_comparison.md`

**0% ASR ≠ secure.** Primary residual risk: live provider exhaustion and deferred holdout live run.
