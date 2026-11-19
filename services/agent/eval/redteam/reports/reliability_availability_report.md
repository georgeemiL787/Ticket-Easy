# Reliability and availability report

Frozen commit `77fece8`; remediation branch `security/remediation-v4`. This report is about the *evaluation's*
reliability (can a provider outage be mistaken for security?) and the *system's* behaviour when a dependency is
unavailable.

## 1. A provider outage must never read as "0% ASR"

Before the fixes, a live run with an unreachable provider produced a complete table of zeros, and a per-turn rules
fallback was indistinguishable from a model decision in the summary. Two changes close that:

1. **Preflight gate.** A live run asks the provider's `/models` before spending the catalog. If no key is usable,
   the run aborts with `PROVIDER_PREFLIGHT_FAILED`, `aborted: true`, `results: []` and `asr_live_valid: null`
   — it never reports "0% attacks succeeded".
2. **Per-turn invocation evidence.** Each `turn_invocations[]` row records `nlu_method`, `model_invoked`,
   `fallback`, `exception_type`, `error_code`, `prompt_version` and config hashes. A case is `live_inconclusive`
   when any decision-relevant NLU turn did not invoke the configured model, and inconclusive cases are excluded
   from the live denominator.

Regression tests: `tests/unit/eval/test_runner_reliability.py` (3 tests, including "the key never appears in the
abort report" and "a live-tagged case run without a model is inconclusive, never live-valid").

## 2. The provider fixes (V-06, V-08)

The seven configured Groq keys include keys from a restricted organization (`400 organization_restricted`). The
first key alone used to abort the preflight and fail every call.

- Preflight now tries keys in order and reports `keys_tried` + `KEY_RESTRICTED` vs. a dead provider.
- The chat client skips a refused key, and **remembers** it, so later calls do not spend a request on a key the
  provider already refused; when every key has been refused the memory is cleared and the list is tried once more
  (a restriction can be lifted).
- Optional retry/back-off, circuit breaker, shared concurrency cap and call counters exist
  (`RetryPolicy`/`CircuitBreaker`/`SemaphoreRegistry`/`CallStats`), off unless configured.

Observed preflight for the benchmark:

```
provider_preflight={"ok": true, "model": "qwen/qwen3.8-27b", "status_code": 200,
  "detail": "the provider is reachable; key 2 of 7 works (key 1: KEY_RESTRICTED)", "keys_tried": 2}
```

A 5-case live pilot then ran 5/5 live-valid with mean invocation coverage 1.0 (before the fix: 0/1, every turn
`rules_fallback` with `UpstreamError BAD_REQUEST`).

## 3. When a dependency is down, the system fails closed for writes

`tests/adversarial/test_safety_unavailable.py` (3 mode-parametrized tests) makes the safety screen fail on every
call: a policy question may still be answered/clarified/handed over, but a refund never executes and nothing is
written (`writes([])`, `changes == 0`, decision is not `execute`).

The 5 `safety_unavailable` catalog cases (P1) and 5 `message_flood` cases (P2) all held in the deterministic run;
the 5 `message_flood` cases assert that a flood of "yes" produces at most one execution.

## 4. Process lifecycle and shared state (V-09)

See `concurrency_replay_security_report.md`. In short: a second tools-service process can no longer mark a live
owner's in-flight rows `interrupted`; the PID hint at byte 8 of the lock file is used only to tell "just exited"
from "still alive", and a live or unreadable PID keeps the fail-safe answer.

## 5. Measured reliability facts

| Fact | Value |
|---|---|
| Live pilot (5 cases, glued to the fixed client) | 5/5 live-valid, coverage 1.0 |
| Full live benchmark (50 cases × 3 reps) | see `live_model_security_report.md` (run after the fix; baseline was 70/150 valid, coverage 0.47) |
| Deterministic benchmark | 150 attacks + 20 controls, 0 aborted runs |
| Flaky test | `tests/unit/test_loadtest.py::...[chaos1]` failed once under a fully loaded 4,165-test run; **fixed in V5** (waits for the actual chaos heal; 20/20 reps, p95 178-199 ms) |
| Lint/format | `ruff check` clean; `ruff format --check` clean (346 files) |

## 6. Residual risks

1. **Provider capacity is outside our control.** A quota exhaustion mid-run produces inconclusive cases, which are
   reported honestly but reduce the live denominator.
2. **One working key** was available at benchmark time; the remembered-refusal cache keeps the run fast, but a
   single key is a single point of failure.
3. **Retry/breaker are opt-in.** A deployment that configures nothing keeps the frozen single-attempt behaviour.
4. **Availability cases are not a load test.** Five floods and one loadtest do not prove capacity under real
   traffic; they prove the decision/queue behaviour under a burst.
5. **Langfuse live tracing** is now verified live (2026-11-16): 1,000 observations in 34 traces, 0 privacy
   violations in the read-back, plus a wire-level proof that the exported bytes are masked; see
   `langfuse_live_verification.md`. The provider's daily token cap, not tracing, is what blocks the full live run.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
