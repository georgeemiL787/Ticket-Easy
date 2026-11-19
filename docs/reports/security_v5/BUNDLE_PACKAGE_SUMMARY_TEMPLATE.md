# Package summary — V5

- **Package:** `Ticket_Easy_Full_Security_Audit_V5.zip`
- **Built:** 2026-11-19
- **Source:** `D:\Ticket-Easy\Ticket-Easy`, branch `security/remediation-v5`, HEAD `__HEAD__`
- **Baseline:** `77fece85f2d5951293e3a5fb7507493a6929f03a` (`77fece8`)
- **V4 (immutable):** `c8f3a31a57bd1d64f3d29e3ffd4b026ed7aa802b`
- **V5 commits:** `79aad2f` (V-01 retrieval), `bec9d07` (V-16 budget), `78185bf` (V-13 heal wait), plus the
  evidence commit `__HEAD__`
- **Files / bytes:** see `FILE_INDEX.csv` (the index is generated from the staged files) · **ZIP SHA-256:** computed
  by the packager after the ZIP is written (reported in the release message, not inside the ZIP itself)

## Findings

| Status | Count |
|---|---:|
| Fixed | 15 |
| Mitigated | 0 |
| Open | 0 |
| Externally blocked | 1 (V-12) |
| **Total confirmed** | **16** |

The nine page-4 findings (V-01…V-09) are all fixed. V-01 is fixed for *retrieval* (the customer predicate is inside
the payload query; a missing identity fails closed). V-13 and V-16, the only V4 items still open/mitigated, are
fixed in V5.

## Verification

- Targeted V-01…V-09 agent regressions: **319 passed**, exit 0.
- Authorization matrix: **26 passed** (16 rows; MCP + backend).
- Tools lifecycle: **6 passed**.
- V-13: **20/20** targeted repetitions; p95 **178–199 ms** vs the 3000 ms limit.
- Full agent suite, run 1: **__FULL_AGENT_1__**
- Full agent suite, run 2: **__FULL_AGENT_2__**
- Full tools suite: **__FULL_TOOLS__** (the one failure is V-12 external drift).

## Integrity and exclusions

- Sealed holdout prompts are excluded (public manifest only; sealed SHA-256
  `fdf04b92d7205cc16b16caa129e53224e2cb048fd0830ccb087410c794b14f10`).
- No credentials, `.env` files or key material; only synthetic test tokens.
- The V4 ZIP and the V4 branch are untouched; this package is additive.
- Reports preserve the measured/not-measured distinction; the live full-corpus ASR remains `null`.
