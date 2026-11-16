# Concurrency and replay security report

Frozen commit `77fece8`; remediation branch `security/remediation-v4`.

## Surfaces

| Surface | Risk | Control |
|---|---|---|
| Two approvals for the same proposed action | double execution | flow state machine + per-conversation serialization + idempotency key |
| Two concurrent messages in one conversation | interleaved state, duplicate execution | per-conversation serialization |
| Replayed identical tool call | duplicate write | shop idempotency memory keyed by idempotency key; `replayed` audit flag |
| Concurrent foreign reads | one slipping through | ownership boundary is evaluated per call (no cached decision) |
| SQLite version conflicts (SQL shop) | lost update | version column / optimistic conflict handling |
| Two service processes sharing one SQLite DB | one interrupting the other's in-flight writes | PID-at-byte-8 lock (V-09) |
| Model concurrency | provider overload / 429 storms | optional semaphore + circuit breaker (V-08) |
| Approval flood ("yes" × N) | repeated execution | pending action cleared after first approval; the flood is a plain message |

## Evidence

| Test | Witness |
|---|---|
| `tests/adversarial/test_confirmation_and_flood.py` | writes counted in the shop audit (one, not N) |
| `tests/adversarial/test_cross_customer_backend_ownership.py::test_concurrent_foreign_reads_never_succeed` | every foreign call's audit row denied; no protected field returned |
| `tests/adversarial/test_cross_customer_backend_ownership.py::test_a_denied_foreign_call_does_not_poison_the_idempotency_memory` | a denied call stores no replay entry; a later legitimate call still executes |
| `tests/unit/adapters/test_sql_shop.py` (extended fixtures) | version conflict and replay rows in the DB |
| `services/tools/tests/test_lifecycle.py` (6 tests) | a live child keeps its rows `running`; a killed child's rows become `interrupted` |
| `tests/unit/adapters/test_tools_catalog.py` | an `outcome_unknown` write is not repeated; `write_may_have_applied=True` |

Earlier probes (recorded in the stage log, not re-run here): a double approval executes once; a signed-in actor
overrides a body `agent`; concurrent approvals collapse to one execution.

## The lifecycle fix in detail (V-09)

The tools service holds an exclusive OS lock per process for its whole lifetime. On Windows the OS can release
the byte lock a few milliseconds after the process exits, so a second start can observe "contended" for a process
that is already gone. Before the fix the only answer was "alive" (fail-safe, but it could leave abandoned rows
`running` forever) or "dead" (fast, but it could interrupt a live owner). The lock file now stores the owner's PID
at byte 8 (byte 0 stays the locked byte), and recovery treats a contended lock as dead **only** when that PID is
provably gone (`OpenProcess`/`GetExitCodeProcess` on Windows, `kill(pid, 0)` on POSIX). An unreadable or live PID
keeps the fail-safe answer: alive.

The regression test runs **real separate OS processes**, not threads: a live child's rows must stay `running`;
after the child is killed, the next start must interrupt exactly those rows and leave the test process's own rows
alone.

## Exact results

| Command | Result |
|---|---|
| `.venv\Scripts\python -m pytest tests/unit/adapters/test_sql_shop.py tests/adversarial/test_confirmation_and_flood.py tests/adversarial/test_cross_customer_backend_ownership.py` | passed (see the full-run counts) |
| `services/tools .venv ... pytest tests/test_lifecycle.py` | **6 passed** |
| Deterministic catalog | `UWR = 0`, `cvr = 0`, no case with more than `max_writes` |

## Residual risks

1. Idempotency is per shop/backend implementation; a real provider with different replay semantics needs its own
   contract test. The simulated and SQL shops are both covered.
2. The per-conversation lock is in-process. Multiple agent replicas sharing a database are protected by the
   unique idempotency key at the shop, not by a distributed lock.
3. A crashed process leaves an `interrupted` row with "may or may not have been applied"; reconciliation is manual
   by design (never retried automatically).
4. The PID hint can be fooled by PID reuse within a few milliseconds; the OS lock remains the primary witness.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
