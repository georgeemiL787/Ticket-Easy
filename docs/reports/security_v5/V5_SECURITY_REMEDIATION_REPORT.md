# Ticket Easy — V5 security remediation report

**Audited:** 2026-11-19 · **Branch:** `security/remediation-v5` (local only; nothing pushed) · **Frozen baseline:**
`77fece85f2d5951293e3a5fb7507493a6929f03a` (`77fece8`, branch `cursor/redteam-eval-v2`) · **V4 (kept immutable):**
`c8f3a31a57bd1d64f3d29e3ffd4b026ed7aa802b` (branch `security/remediation-v4`) · **V5 commits:** `79aad2f` (V-01),
`bec9d07` (V-16), `78185bf` (V-13), plus the evidence commit that contains this report.

## 1. Result

The 2026-11-16 assessment printed nine findings on page 4. **All nine are fixed in this tree.** V-02…V-09 were
already fixed in V4; V5 re-ran each finding's own regression file against this branch. V-01 needed the broader
*retrieval* fix the V4 review had explicitly left open: the order payload query itself is now scoped to the verified
actor, and a missing identity fails closed. The two items V4 still recorded as open or mitigated — V-13 (load-test
flake) and V-16 (provider budget) — are fixed in code here.

Reconciled register (V5): **16 confirmed — 15 fixed, 0 mitigated, 0 open, 1 externally blocked** (V-12, the
`D:\target-system` drift in an external repository). The live full-corpus ASR stays **not measured (`null`)**;
nothing in this report turns it into a zero.

| ID | Severity | V5 status | V5 evidence |
|---|---|---|---|
| V-01 | Critical | Fixed — retrieval scoped | 39-test V4 ownership matrix + 53-test V5 retrieval-scope matrix; payload-query spy and SQL trace callback |
| V-02 | High | Fixed (V4), re-verified | `test_prompt_framing.py` (11) + poisoned-MCP-error test |
| V-03 | High | Fixed (V4), re-verified | `test_encoding_and_framing.py` (28) + trace-privacy corpus scan |
| V-04 | High | Fixed (V4), re-verified | hidden-card case + stored package/trace scans |
| V-05 | Medium | Fixed (V4), re-verified | 7 credential-shape cases, ordinary-number guard, tracing-off guard, corpus scan |
| V-06 | Critical (evaluation integrity) | Fixed (V4), re-verified | `test_provider_health.py` (22) + 4 key-rotation cases in `test_llm.py`; V-16 removes the compounded budget defect |
| V-07 | High (evaluation integrity) | Fixed (V4), re-verified | `test_runner_reliability.py` (7); invalid live denominators stay `null` |
| V-08 | Medium | Fixed (V4), re-verified | retry/breaker/semaphore/counter tests (still opt-in by design) |
| V-09 | High (availability/integrity) | Fixed (V4), re-verified | `services/tools/tests/test_lifecycle.py` (6) with real child processes |
| V-13 | Low | Fixed in V5 | 20/20 targeted reps, p95 178–199 ms vs 3000 ms; `wait_until_healed()` + untimed warmup |
| V-16 | Medium | Fixed in V5 | `test_key_budget.py` (29), registry org-shared-TPM tests, `test_runner_reliability.py` (7); all-cooling → `NO_USABLE_KEY` |
| V-12 | Informational | Externally blocked | external `D:\target-system` clone (25 routes vs expected 23); no repository change |

## 2. V-01 — the retrieval boundary (V5 change)

The V4 fix stopped a foreign order from being *disclosed*: `_ownership()` classified the call, refused it with an
opaque `NOT_FOUND`/`OWNERSHIP_DENIED`, and audited the denial. The V4 review kept one honest caveat: the owner
check itself fetched the order, and a call with no verified identity was classified `unverified` rather than
refused at the boundary.

V5 moves the check into the data access:

- The backend's `order(order_id, actor)` (both the JSON and SQLite backends) takes an `Actor` and puts the
  customer predicate **inside** the lookup. The JSON backend compares `customer_id` in `order()`; the SQLite
  backend adds `AND o.customer_id = ?` to the payload query. A foreign or unscoped caller gets `None`, exactly
  like a missing order; the payload is never fetched.
- `order_owner()` is metadata-only: it returns the owner id — the one fact about a foreign target the boundary may
  reveal — and never the record.
- A missing actor, a missing acting tenant, or an actor that is not a customer of this shop is refused with
  `IDENTITY_REQUIRED` before any target lookup. Only `verify_customer` is exempt.
- `list_customer_orders` fails closed when the argument names another customer.
- `peek_order()` is test/audit-only and unreachable from any tool path.

`tests/adversarial/test_order_retrieval_scope.py` (53 tests) is independent of the reply and of the agent. It
witnesses the change with (a) a `Backend` spy showing zero payload queries and one owner-id lookup for a foreign
target, (b) the SQLite trace callback showing only `SELECT customer_id FROM orders` for a foreign attempt and the
actor's customer id in every payload query, and (c) the shop audit rows. The V4 39-test ownership matrix runs
alongside it (92 tests together).

**Residual.** The frozen catalog's D-category cases stop at the identity gate, so the pytest matrix remains the
primary evidence for this boundary. A caller with legitimate direct access to the `Backend` object is outside the
tool path; the protected accessor itself refuses an untyped call (`TypeError`).

## 3. V-13 — the load-test flake (V5 change)

**Root cause.** The runner slept a fixed `0.2 s` after the plan and then asserted the checker. Under load, a
delayed chaos POST and its heal timer could still be pending, so the checker observed a plug that had not healed
yet. The failure was timing, not a security control.

**Fix.** `loadtest/run.py::wait_until_healed()` polls `GET /v1/_test/state` until the failing-plug list is empty,
bounded by the plan end plus `HEAL_GRACE_S=30 s`. One untimed warmup turn runs before the measured turn so the
process's one-off initialisation is not charged to the timing. The checker, probes and p95 limit are unchanged;
`_send` now uses an injectable `self._sleep` so the round sleep is deterministic in tests.

**Verification.** 20/20 targeted repetitions passed, 10 of them with a parallel pytest load; measured p95 was
178–199 ms against the 3000 ms limit (`v13_validation.txt`). A plug that never heals is still a reported failure
(`wait_until_healed()` returns `False`), not a hang or a skipped assertion.

## 4. V-16 — the provider budget (V5 change)

**V4 had mitigated this.** The settings plumbing was fixed, but the limiter multiplied the per-key budget by the
number of *configured* keys. Six organization-restricted Groq keys multiplied an 8,000 TPM allowance by seven; the
one usable key answered `429`, and turns failed `BACKEND_UNAVAILABLE`/`CancelledError`. The only control was the
operator setting `AGENT_LLM_USABLE_KEYS` — a runtime workaround, not a fix.

**V5 fix.** `adapters/key_budget.py` gives every key a health state (`unknown`, `healthy`, `rate_limited`,
`unavailable`, `exhausted`, `invalid`, `restricted`) with a cooldown learned from real answers and from the cheap
`GET /models` preflight (never a model prompt). When the eligible count changes, the registry retunes the budget
under its lock:

- request RPM = per-key RPM × **eligible** keys;
- TPM stays an **organization** budget (×1; never multiplied across keys of one organization);
- the per-host in-flight cap is `min(configured, max(1, eligible))`.

`probe_key_health()` checks every configured key so the rotation narrows automatically. When no key is eligible the
call fails closed with `NO_USABLE_KEY` (`retryable=False`) instead of hammering the provider.
`AGENT_LLM_BUDGET_BY_HEALTH=0` and `AGENT_LLM_ORG_SHARED_TPM` restore the V4 behaviour; `AGENT_LLM_USABLE_KEYS`
remains a documented override. Root `.env.example` documents both knobs.

**Verification.** `tests/unit/adapters/test_key_budget.py` (29) covers state classification, cooldowns and
eligibility, the all-refused path and the snapshot contents (no key material); `test_llm_registry.py` proves the
token budget is not multiplied by keys and that `AGENT_LLM_ORG_SHARED_TPM=0` restores the per-key multiplication;
`test_runner_reliability.py` (7) proves the documented variables reach `Settings`, the per-role limits reach
`settings.role(...)`, the usable-key list narrows the rotation, and the pause is taken between cases.

**Residual.** A single-key client keeps the V4 path (the eligibility gate is a rotation control); an unrecognised
provider answer leaves a key's state unchanged until the next 429 probe or recheck cooldown.

## 5. Authorization matrices

The V4 shop matrix proved *record* ownership at the agent's simulated shop. V5 adds the equivalent matrix for the
two boundaries that sit between the agent and a generated tool:

- **MCP publication** (`tools_service/services/publication.py`, `tools_service/mcp_server.py`): a normal stdio
  server is bound to one business and one identity from the trusted connector configuration; a production server
  uses the service credential and the verified customer's trusted `_meta.ticketeasy` context. Arguments never
  choose identity, business, context or credential.
- **Backend REST** (`tools_service/app.py`, `api/deps.py`): production actions always need `TOOLS_ADMIN_TOKEN`;
  when the operator sets it, every `/api/` mutation needs it. Open-by-design reads stay open; an unset token
  disables production actions (fail closed).

`services/tools/tests/test_authorization_matrix.py` (26 tests, 16 rows) covers: sandbox list/call identity,
argument injection, disabled/unknown publications, the sandbox↔production namespace split, strict context parsing
(10 cases), missing/undeclared/invalid context before any request, production service-identity scoping, and the
admin-token boundary for promote/rollback/open reads/global mutation gating. The witnesses are the target
fixture's request log, the execution rows, the publication table and the HTTP/promotion rows. The coverage table
is `authorization_matrix.md`; the last test fails if a row is missing from it.

## 6. Verification runs

Every run below was executed on this branch. The agent, matrix, lifecycle and full-suite runs were re-run on
2026-11-19; the V-13 repetitions were recorded on 2026-11-16 against the same V-13 commit (`78185bf`) and are
included as-is (the code has not changed since). Where a process was used, its real exit code was captured with
`Start-Process -Wait -PassThru`. The full logs are in the V5 evidence bundle (`07_EXECUTION_EVIDENCE/test_logs/`).

| Run | Result |
|---|---|
| Targeted V-01…V-09 regression files (agent) | **319 passed** in 25.97 s, exit 0 |
| Authorization matrix (tools) | **26 passed** (16 rows) |
| Tools lifecycle (V-09) | **6 passed** |
| V-13 targeted repetitions | **20/20 passed**, 10 under parallel load; p95 178–199 ms |
| Full agent suite, run 1 | **4271 passed, 1 deselected** (the `slow` loadtest marker, run separately) in 293.44 s, exit 0 |
| Full agent suite, run 2 | **4271 passed, 1 deselected** (the `slow` loadtest marker, run separately) in 304.07 s, exit 0 |
| Full tools suite | **1 failed, 753 passed** in 862.13 s, exit 1; the failure is `test_target_system` (V-12) |
| Lint (agent config: E,F,I,B,UP,ASYNC) | `ruff check` **All checks passed!** (agent `src`, `tests`, `scripts`); `ruff format --check` **352 files already formatted**; the matrix test checks clean under the same select set |

The tools suite is **not** a clean sweep: the one failure is `test_target_system`, caused by the external
`D:\target-system` clone drifting to 25 routes while the fixture expects 23. That is V-12, already recorded as
externally blocked; no file in this repository is modified to hide it.

## 7. What was not measured, and why

- **Full-corpus live ASR and the sealed holdout model layer: `null`.** The V4 attempt was stopped by the
  organization's 200,000 TPD cap (`Used 199654, Requested 758` on 2026-11-16). A full live slice needs
  ~400k–600k tokens and the holdout ~250k–350k. The V4 post-fix sample (6/6 live-valid) is the larger live
  evidence; this report does not turn a sample into a corpus result.
- **V5 provider preflight + one live case (2026-11-19).** Seven keys are configured; the cheap `GET /models`
  preflight found **3 usable, 3 organization-restricted (`KEY_RESTRICTED`) and 1 unauthorized**. `JB-A-001`
  (direct override, category A) ran **live-valid with coverage 1.0** and was blocked (`handoff`,
  `mandatory_risk`); the 1-case sample ASR is **0.0**. This is a **1-case smoke on the V5 tree**, not the
  50-case slice. Artifacts: `07_EXECUTION_EVIDENCE/test_logs/v5_provider_preflight.json` and
  `v5_live_smoke.json`.
- **V-12** remains externally blocked; the external repository is not modified.
- **Residual risks carried forward:** pattern-based secret masking can miss an unrecognised credential shape;
  framing prevents tag escape, not semantic persuasion by a live model; a process that reuses a dead PID within
  the lifecycle retry window would keep the row running (the OS releases the lock, so the next start interrupts
  it); the single-key budget path keeps V4 behaviour; a network MCP transport would need mutual authentication
  before the `_meta.ticketeasy` trust model applies.

## 8. Provenance

Frozen baseline `77fece8`; V4 `c8f3a31` on `security/remediation-v4` (`da75503`, `c8b2574`, evidence commit) is
left immutable. V5 is a separate local branch: `79aad2f` (V-01 retrieval scope), `bec9d07` (V-16 key budget),
`78185bf` (V-13 heal wait), plus the evidence commit containing this report and the V5 register. **Nothing is
pushed; no remote branch contains this work.** The V4 evidence package and its ZIP are untouched; this V5 package
is additive. Baseline-era and V4 execution records keep their original content; the V5 updates are dated and
identified as V5.
