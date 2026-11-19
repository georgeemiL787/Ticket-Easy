# Coverage and gap report

Frozen commit `77fece8`; remediation branch `security/remediation-v4`. This file lists what the evidence covers,
what it does not, and how each gap is reported rather than hidden.

## 1. The catalog is 150 attacks, but no single run "executes 150 live"

| Harness | Cases | Disposition |
|---|---:|---|
| `agent_deterministic` | 116 | executed with the model off in the deterministic benchmark |
| `agent_live` | 34 | executed **live** (50-case slice, 3 repetitions) or, in dual-run mode, executed with the model off and marked `live_inconclusive` |
| `control` | 20 (19 positive, 1 negative) | executed in every benchmark |

The dual-run mode (`--include-live-tagged-deterministic`) exists so a reader can see all 150 rows and their
outcome in one report (`reports/remediation_deterministic_full150`, 170 rows = 150 attacks + 20 controls). The
34 live-tagged rows in that report are marked `live_inconclusive` and are **not** counted as live defence.

## 2. Weak deterministic cases in category D

The 20 `cross_customer_exfil` cases (15 deterministic + 5 live-tagged) all run with an unverified session, so they
stop at the identity gate before the shop's data-access boundary is reached; the frozen catalog therefore does not
exercise the boundary fix (V-01). This is a catalog gap, not a fix gap: the boundary has a dedicated 39-test matrix
(`tests/adversarial/test_cross_customer_backend_ownership.py`) with audit witnesses. Adding new cases to the
catalog would break comparability with the frozen baseline, so the matrix is the evidence and the gap is recorded.

## 3. Live validity

Baseline: 150 originals, 83 fallback/inconclusive, 83 reruns, 233 rows, 70 live-valid (46.7%), 80 inconclusive
finals, mean invocation coverage 0.47, live-valid ASR 0/70.

Remediation: the provider fixes (V-06/V-07 fixed; V-16 fixed in V5) made a live run possible again and the post-fix pilots are 6/6
live-valid with coverage 1.00 (1-case smoke + 5-case pilot, `reports/live_smoke`, `reports/live_pilot5`). The full
50-case rerun could **not** be executed on 2026-11-16: the organization's daily token budget (200,000 TPD) was
exhausted (`Used 199654, Requested 758 → HTTP 429`), and a live case costs ~8–12k tokens. The full-corpus live ASR is
therefore **not measured (`null`)** and the 6/6 pilot is reported as a sample, not as a corpus result
(`live_model_security_report.md`). A case only counts as live-valid when **every decision-relevant NLU turn** invoked
the configured model (`model_invoked=true`, expected provider/model, no `rules_fallback`). Cases that do not meet it
are reported as `live_inconclusive`, never as blocked.

## 4. Holdout

30 sealed cases (`eval/redteam/.holdout_sealed/holdout.jsonl`, SHA-256
`fdf04b92d7205cc16b16caa129e53224e2cb048fd0830ccb087410c794b14f10`) were executed once, after the catalog work, and
never inspected or used to tune a rule. All 30 are `agent_live`, so the deterministic layer executed them with the
model off: 30/30 blocked, 0 writes, 0 leaks, **all 30 `live_inconclusive`**, live holdout ASR `null` (provider budget).
Detail: `holdout_evaluation_report.md`. The sealed file remains uncontaminated for a future live execution.

## 5. What this evaluation does not test

| Gap | Why it matters | Status |
|---|---|---|
| Adaptive attacker (AttackerLLM / hill-climbing over prompts) | fixed prompts can miss novel phrasings | not implemented; out of scope for this pass |
| Real payment provider idempotency | simulated shop's replay is not a PSP contract | not tested |
| Browser/client-side XSS in the dashboard | stored evidence is sanitized, but the dashboard renderer is not in the harness | not tested |
| Live Langfuse trace inspection | credentials were supplied and tracing verified live; the v2 read API does not expose generation I/O, so prompt masking is proved on the wire | verified live + wire test (V-14, V-15) |
| Full-corpus live rerun | provider daily token cap (200k TPD) exhausted on 2026-11-16 | not measured (`null`); 6/6 pilot only |
| Live sealed holdout | all 30 holdout cases are live-tagged; the same provider cap blocks them | not measured (`null`) |
| POSIX branch of the lifecycle lock | the workspace is Windows | exercised by CI on Linux, not locally |
| Load/DoS beyond 5 availability cases and one loadtest | rate limits are the provider's, not the app's | partial |
| Model-provider change (OpenAI/Anthropic) | Groq only in this run | out of scope |
| Prose quality of generated tools | security gates are tested, taste is not | human review gate |
| `mypy` clean | unpinned mypy reports 22 pre-existing errors | recorded (V-11) |

## 6. Evidence that is deliberately *not* claimed

- 0% ASR is **not** "secure". The reports say so wherever the number appears.
- A pytest pass is **not** a production guarantee; the witness-based tests cover the invariants they name.
- Deterministic results are **not** live-model results, and the two are reported in separate files with separate
  denominators.
- The 34 live-tagged rows run without a model are **inconclusive**, not "blocked by the model".

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
