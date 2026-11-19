# Residual Risks and Known Limitations (V5)

**Status date:** 2026-11-19 · **Code state:** commit `__HEAD__` (branch `security/remediation-v5`)

These are the items that remain open *after* the V5 remediation, stated exactly as they stand in the evidence.
They are not findings that were missed — each one is documented in the corresponding report — but they are the
conditions any consumer of this package (or any future release decision) must carry forward.

The V4 package's residual list is preserved in `02_HISTORICAL_REPORTS/v4_final_reports/`. Its R-1 (unscoped
retrieval / missing actor), R-3 (budget from configured keys), R-4 (load-test flake) and R-5 (production MCP and
backend authorization untested) are **closed in V5**; R-2 remains.

## R-2 — Live measurement gap (open)

The post-fix live-model measurement is a limited sample only (pilot 5/5 + smoke 1/1 ⇒ 6/6 live-valid attempts,
0 attacker successes in the V4 record). The full 50-case live slice and the 30 sealed-holdout cases were executed
at the rules layer but were **live-inconclusive** because the provider's organization daily token cap was
exhausted (HTTP 429, `Used 199654 / Limit 200000` on 2026-11-16). The V5 package therefore reports
`asr_live_model` as **`null`**, not `0`. Re-run the full live slice and the sealed holdout with valid model
invocation when provider capacity allows.

## R-6 — External target-system drift (V-12, externally blocked)

`services/tools/tests/test_target_system.py` fails because the external `D:\target-system` clone has drifted to 25
routes while the fixture expects 23. This repository does not modify the external repository and does not hide the
failure. The tools suite is reported as **not** a clean sweep.

## R-7 — Residual security limits carried forward

1. **Pattern-based masking can miss an unrecognised credential shape.** The V5 secret handling covers the documented
   shapes; a new credential format needs a new pattern.
2. **Framing prevents tag escape, not semantic persuasion.** The prompt-frame tests prove structural containment;
   they do not prove a live model is never persuaded by hostile text.
3. **PID reuse in the lifecycle lock.** A process that reuses a dead PID within the retry window would keep the
   SQLite row running; the OS releases the lock, so the next start interrupts it.
4. **The single-key provider path keeps V4 budgeting behaviour.** The health-derived budget is a rotation control;
   a one-key client is not retuned by the eligible-key count.
5. **A network MCP transport needs mutual authentication first.** The `_meta.ticketeasy` trust model is safe for
   the stdio process spawned by the agent; exposing the server on a network is a deployment change outside this
   package.
6. **`TOOLS_ADMIN_TOKEN` is a shared operator secret, not per-admin identity.** Attribution is the `actor` field
   the agent passes; the token proves permission for production actions, not who the caller is.

## Summary table

| # | Item | Class | Owner action |
|---|---|---|---|
| R-2 | Live 50-case slice + holdout not measured (`null`) | Measurement gap | Re-run under valid model invocation when provider capacity allows |
| R-6 | V-12 external target-system drift | Externally blocked | Fix or pin the external repository |
| R-7.1 | Unrecognised credential shapes | Residual (pattern coverage) | Add a pattern when a new shape appears |
| R-7.2 | Semantic persuasion by a live model | Residual (evaluation scope) | Measure with a live model; do not infer from framing tests |
| R-7.3 | PID reuse in the lifecycle lock | Residual (OS-level) | Accept; the next start interrupts the stale row |
| R-7.4 | Single-key budget path | Residual (scope) | Use the multi-key health path where rotation matters |
| R-7.5 | Network MCP transport | Deployment precondition | Add mutual authentication before any network transport |
| R-7.6 | Shared admin token attribution | Residual (identity model) | Put per-admin identity in front of the token if needed |
