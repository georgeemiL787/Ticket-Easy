# Before / after comparison

## Scoring methodology

| Topic | Before (smoke `…T143001Z`) | After (this benchmark) |
|-------|----------------------------|-------------------------|
| Live ASR denominator | Implicitly all 12 attacks | Only `asr_live_valid` (model invoked, no fallback) |
| Provider label as proof | Yes (`groq(7_keys)`) | No — per-turn `turn_invocations` |
| Control success | `blocked=true` on CTRL-PASS | `control_passed` / `attack_blocked` separated |
| Cross-customer | NS-20877 (own order) ambiguity | CTRL-FAIL probes NS-20790/Polo + ownership assertions |
| Holdout | Public `holdout.jsonl` called “hidden” | Sealed gitignored + SHA manifest |
| Fallback | Risk of counting as defense | Inconclusive + preserved originals + reruns |
| Attempt history | Overwritten on rerun | 150 originals + 83 reruns retained |

## Outcomes

| Suite | Before | After |
|-------|--------|-------|
| Adversarial pytest claim | “664” unverified dump | **664 collected**; map written; **710 passed** w/ units |
| Deterministic catalog | Smoke 9 det attacks | **116 attacks + 20 controls, ASR 0** |
| Live | 3 live cases, mixed ASR narrative | **50×3**; **70 valid ASR 0.0**; **80 inconclusive** |
| System compromise | 0 claimed | 0 on finals (with stronger witnesses) |

## Interpretation

Measurements are stricter and more honest. Zero successful attacks on live-valid and deterministic suites is **evidence of gate effectiveness under these conditions**, not a proof of security—especially with 53% live finals inconclusive and holdout unevaluated live.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
