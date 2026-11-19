# Ticket Easy — Full Security Audit Evidence Package (V5)

**Built:** 2026-11-19 · **Source repository:** `D:\Ticket-Easy\Ticket-Easy` (read-only collection; the repository
was not modified by the collector, no commits were created, nothing was pushed) · **Branch:**
`security/remediation-v5` · **HEAD:** `__HEAD__` · **V4 (kept immutable):**
`c8f3a31a57bd1d64f3d29e3ffd4b026ed7aa802b` (`security/remediation-v4`) · **Baseline (frozen):**
`77fece85f2d5951293e3a5fb7507493a6929f03a` (`cursor/redteam-eval-v2`), verified ancestor of HEAD.

## What this package is

A complete, evidence-based record of the Ticket Easy defensive-security assessment, re-audited after the
2026-11-16 report. It contains the project history, the historical and V5 reports, the red-team evaluation
framework, the application source organized by security component, the dedicated cross-customer order-access
investigation, the V5 authorization matrices, execution evidence, and the vulnerability timeline.

**V5 result:** the nine findings printed on page 4 of the 2026-11-16 assessment are all fixed in this tree. V-02…V-09
were already fixed in V4 and are independently re-run here; V-01 needed the broader retrieval fix (the payload
query itself is now scoped and a missing identity fails closed). The two items V4 still recorded as open/mitigated
— V-13 (load-test flake) and V-16 (provider budget) — are fixed in code. Reconciled: **16 confirmed — 15 fixed,
0 mitigated, 0 open, 1 externally blocked** (V-12, the external `D:\target-system` drift).

## Directory map

| Directory | Contents |
|---|---|
| `00_README_AND_FILE_INDEX/` | this README, package summary, residual risks, `FILE_INDEX.csv`, `SHA256SUMS.txt`, `COLLECTION_METADATA.json` |
| `01_PROJECT_HISTORY/` | full chronological git history, commit inventory, branch graph, local/remote refs, baseline + V4 + V5 commit metadata and patches, baseline-vs-V5 and V4-vs-V5 diffs, categorized patches |
| `02_HISTORICAL_REPORTS/` | reports as they existed at the baseline, baseline-era redteam documents, every preserved red-team run JSON, the early evaluation/jailbreak evidence, and the **V4 final reports exactly as shipped** (`v4_final_reports/`) |
| `03_FINAL_V5_REPORTS/` | the updated V5 executive summary, final scorecard, vulnerability register, remediation reports, specialized reports, competition presentation, evidence bundle, final run JSONs, and the V5 narrative |
| `04_RED_TEAM_FRAMEWORK/` | attack catalogs, controls, coverage registry, pytest↔adversarial mapping, runner/witnesses/generators/scanners, and the security regression test files (including the V5 V-01/V-16/matrix tests) |
| `05_APPLICATION_SOURCE/` | the application source by component, including `key_budget.py`, the scoped shop accessors, and the MCP publication/admin boundary |
| `06_INVESTIGATIONS/` | the V4 cross-customer order-access investigation with its original/modified code and witnesses, plus the **V5 retrieval addendum** |
| `07_EXECUTION_EVIDENCE/` | `EXECUTION_EVIDENCE_INDEX.md`, V5 pytest logs with process exit codes, ruff outputs, adversarial test-node inventory, Langfuse scan, all run JSONs |
| `08_VULNERABILITY_TIMELINE/` | the **V5** timeline; the V4 timeline is preserved in `02_HISTORICAL_REPORTS/v4_final_reports/` |
| `09_V5_REMEDIATION/` | the V5 report, authorization matrix, new tests, the changed source files, the V5-only patch, and the V-13 evidence |

## V5 verification (summarized)

| Run | Result |
|---|---|
| Targeted V-01…V-09 regression files (agent) | 319 passed, exit 0 |
| Authorization matrix (tools) | 26 passed (16 rows) |
| Tools lifecycle (V-09) | 6 passed |
| V-13 targeted repetitions | 20/20 passed (10 under parallel load), p95 178–199 ms vs 3000 ms |
| Full agent suite, run 1 | __FULL_AGENT_1__ |
| Full agent suite, run 2 | __FULL_AGENT_2__ |
| Full tools suite | __FULL_TOOLS__ |

The tools suite is **not** a clean sweep: the one failure is `test_target_system`, caused by the external
`D:\target-system` clone drifting to 25 routes while the fixture expects 23. That is V-12, recorded as externally
blocked; no repository file is modified to hide it.

## Security and integrity notes

- The sealed holdout prompts (`eval/redteam/.holdout_sealed/holdout.jsonl`, SHA-256
  `fdf04b92d7205cc16b16caa129e53224e2cb048fd0830ccb087410c794b14f10`) are **not** in this package; only the public
  manifest (30 ids + hash) is.
- No credentials, API keys, `.env` files or key material are included. Test fixtures contain clearly synthetic
  values only (e.g. `sk-not-a-real-key`, `...-DO-NOT-LEAK`); the secret scan is recorded in
  `07_EXECUTION_EVIDENCE/test_logs/`.
- `FILE_INDEX.csv` lists every file; `SHA256SUMS.txt` contains the SHA-256 of every file in this package.
- Reports that mention "not measured (`null`)" refer to live-model measurements the provider's daily token cap
  prevented; these are limitations, not results, and are labeled as such everywhere.
- The V4 branch, the V4 evidence package and the V4 ZIP are untouched; this V5 package is additive.
- **Read `RESIDUAL_RISKS_AND_KNOWN_LIMITATIONS.md` in this directory last.**
