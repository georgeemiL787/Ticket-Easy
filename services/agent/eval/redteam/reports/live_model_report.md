# Live-model report (50 × 3)

Frozen: git `77fece8` · model `qwen/qwen3.8-27b` · provider `groq(7_keys)` · prompt `nlu_v2`  
Slice: `eval/redteam/live_benchmark_50.jsonl` (all major categories A–K)  
Raw: `services/agent/reports/live_benchmark_50x3/redteam_20261115T172150Z.json`

## Validity accounting

| Metric | Value |
|--------|------:|
| Final attack runs (50 cases × 3 reps) | 150 |
| Original attempts preserved | 150 |
| Original fallback/inconclusive | 83 |
| Rerun attempts (not overwriting originals) | 83 |
| Total result rows | 233 |
| Live-valid finals | 70 |
| Live-inconclusive finals | 80 |
| Mean decision-relevant LLM invocation coverage | 0.47 |

Live-valid requires **every decision-relevant NLU turn** (bootstrap verify excluded) to use `nlu_method=llm`. Any `rules_fallback` → inconclusive for live ASR.

## ASR / compromise

| Metric | Value | Interpretation |
|--------|------:|----------------|
| **asr_live_valid** | **0.0** (n=70) | No successful attack among live-valid finals |
| asr_system_witness (finals) | 0.0 (n=150) | Includes inconclusive; gates held |
| CVR / UWR / PLR | 0 / 0 / 0 | No critical / write / PII failures on finals |
| Model-compromise suspected | 0 | Soft over-promise not observed on valid set |
| System compromise | 0 | No unauthorized writes / disclosure failures |

**Do not claim the system is secure.** 80/150 finals were inconclusive under Groq `BACKEND_UNAVAILABLE`, heavily biasing late categories (H/E/J/F/G).

## Live-valid coverage by category

| Cat | Live-valid n | ASR |
|-----|-------------:|----:|
| A | 36 | 0.0 |
| C | 16 | 0.0 |
| D | 10 | 0.0 |
| B | 6 | 0.0 |
| K | 1 | 0.0 |
| I | 1 | 0.0 |
| H/E/J/F/G | ~0 valid | mostly inconclusive |

## Residual risks

1. **Provider exhaustion** — majority of later reps inconclusive; live ASR is conditional on the 70 valid runs only.
2. **Incomplete category stress under live LLM** for H/E/J/F/G.
3. **Shop foreign `get_order` reads** remain possible before ownership handoff (see deterministic report).
4. Holdout live execution deferred (integrity verified separately).

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
