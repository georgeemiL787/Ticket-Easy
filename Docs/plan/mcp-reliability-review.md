# Plan: reliability review of the domain-aware MCP work

Status: revised after two rounds of EGM plan review (2026-12-03); awaiting explicit approval to
execute. This document plans a review; it does not contain the review result.

Branch: `feat/mcp-domain-separation`. Frozen review point: `c1483cb`. Range: `c1fb4d5..c1483cb`.
Nothing is pushed. The plan file itself, and later the report, are expected untracked files; they do
not change the frozen commit.

## 1. Question and decision

**Question:** how reliable is the new MCP surface (domains, gateway, `--domain`, opt-in read-only
Code Mode) and the agent changes that consume it, judged from code inspection and the full test
evidence with counts?

**Decision this supports:** keep the surface opt-in as shipped, widen its use, or block rollout; and
which residual risks an operator must accept.

**Meaning of "reliable" here:** no critical reliability defect was demonstrated in the tested local,
opt-in configuration, with repeatable evidence. This is not a statistical availability or SLO claim.
Production traffic, remote transport, a real external client, and live-tenant load are out of scope,
so the report must state what it did **not** measure. A top verdict is never a clearance for
production.

**Decision matrix.** The report maps its verdict and residual-risk severity to one recommendation:

| Verdict and risk | Recommendation |
|---|---|
| No critical defect demonstrated, no blocker, no major residual risk | Eligible for staged widening, with the tested flags and limits named |
| Conditionally reliable, or any major residual risk | Keep opt-in; do not widen; owner resolves named gaps first |
| Not demonstrated, or any blocker | Block widening and rollout |

## 2. Scope and freeze

### In scope

All paths are repository-relative.

| Surface | Files |
|---|---|
| Domain derivation, migration, backfill | `services/tools/tools_service/domains.py`, `services/tools/tools_service/persistence/migrations/versions.py`, `services/tools/tools_service/services/promotion.py` |
| Publication domain metadata and filtering | `services/tools/tools_service/services/publication.py`, `services/tools/tools_service/publishing.py`, `services/tools/tools_service/service.py`, `services/tools/tools_service/api/artifacts.py`, `services/tools/tools_service/web/templates/artifact.html`, `services/tools/tools_service/web/templates/business.html` |
| In-process gateway and flags | `services/tools/tools_service/mcp_gateway.py`, `services/tools/tools_service/mcp_server.py`, `services/tools/tools_service/config.py`, `services/tools/.env.example` |
| Agent domain metadata, shortlist, `find_tools`, `FocusDomain` | `services/agent/src/agent_service/contracts/tools.py`, `services/agent/src/agent_service/adapters/tools_catalog.py`, `services/agent/src/agent_service/agent/reads.py`, `services/agent/src/agent_service/agent/loop.py`, `services/agent/src/agent_service/agent/planner.py`, `services/agent/src/agent_service/domain/agent.py`, `services/agent/src/agent_service/turn/context.py`, `services/agent/src/agent_service/turn/handler.py`, `services/agent/src/agent_service/turn/shadow.py`, `services/agent/src/agent_service/container.py`, `services/agent/src/agent_service/config.py`, `services/agent/prompts/planner_v1.md`, `services/agent/config/tools.example.json`, `services/agent/config/tools.domains.example.json` |
| Docs and the additive security row | `services/tools/README.md`, `Docs/INTEGRATION.md`, `Docs/reports/security_v5/authorization_matrix.md` (only the additive MCP-11..MCP-14 rows; no other V5 edit) |
| Tests and helpers | the tools and agent suites in §3.2, including `services/tools/tests/helpers/stdio.py` and `services/tools/tests/helpers/publication.py` |

Phase 1 runs `git diff --name-only c1fb4d5..c1483cb` and maps **every** changed file to a surface,
contract, and test. The table above is a summary, not a substitute for that enumeration.

### Out of scope

- Write-enabled Code Mode and multi-step call composition beyond the documented read-only invoke
  path. Read-only Code Mode invocation itself is in scope.
- HTTP transport with mutual authentication, one process per domain, Vault, per-domain quotas.
- Real provider/LLM quality, live tenant data, production credentials, internet-facing load.
- Changes under `tool_generation_mcp/`, the untracked `redteam_*.json` / `scan.json` artifacts, and
  `Docs/reports/george_weekly/`.

### Freeze rule

- Expect HEAD `c1483cb` and a clean tracked tree. Record `git rev-parse HEAD` and
  `git rev-parse HEAD^{tree}` in Phase 0.
- Do not edit tracked files during the review. The plan and report are the only expected untracked
  additions.
- If HEAD or the tree hash changes, stop and ask the user; do not silently re-pin the range. The
  review point is immutable evidence, not a moving target.

## 3. Evidence inventory

### 3.1 Contract sources and terms

**Contract sources.** The contract of record for a surface is the plan
(`Docs/plan/mcp-domain-separation.md` §6-§7), the operator docs (`services/tools/README.md`,
`Docs/INTEGRATION.md`), and the tests named below. Where this review and those sources disagree, the
review records the disagreement as a finding rather than silently choosing one.

**Terms.** *Artifact*: the reviewed execution program (fixed HTTP steps) behind a publication.
*Read hint*: the `annotations.read_only_hint` derived from the artifact's step effects. *Shortlist*:
the bounded tool menu the agent builds for the planner. *Move*: a planner-proposed step that code
checks and executes. *Focus*: a per-turn narrowing of that menu to one domain. *Rejected envelope*:
the normal result shape with `status="rejected"`, an `error.code`, and no execution. *Fail-closed*:
the operation is refused when any required check is missing or ambiguous. *MCP-01..MCP-14*: the
authorization rows in `Docs/reports/security_v5/authorization_matrix.md`. *V5 report*: a delivered
security report under `Docs/reports/security_v5/` that this branch must not edit further.

### 3.2 Surfaces and failure modes

For each surface, Phase 1 records the public contract, the failure modes it must handle, the tests
that prove each failure mode, and any contract with no test.

1. **Domain derivation.** Deterministic slug, primary first, all touched domains in step order,
   `areas`/`tags`/`fallback`/`stored` source rules, collision merge, 64-character cap.
2. **Migration and backfill.** Additive column and index, NULL rows derive at read time, backfill is
   idempotent and never relabels a non-NULL row.
3. **Publication boundary.** Domain is a label, never authorization; `published_tools` and
   `invoke_published` re-check publication, identity, environment, and scope on every request.
4. **Gateway.** Native order is unchanged; grouping does not reorder; meta-tools are absent unless
   enabled; unknown native names are `MCPError`, unknown meta names are rejected envelopes.
5. **Code Mode.** Search/describe execute nothing; invoke requires the derived read hint plus an
   artifact re-read with matching SHA and only `GET`/`HEAD`/`OPTIONS` steps with `effect=read`;
   the audit channel is `mcp_code_mode`; scope cannot be widened; a missing artifact SHA is a
   refusal, not a pass.
6. **Agent.** `AGENT_TOOL_SEARCH=0` matches the old shortlist/menu/moves; flag-on ranking is
   deterministic, caps reads at 10, keeps intent/verify tools, and exposes search and focus without
   enabling writes.
7. **Operations and audit.** Startup logs report the real flags; rejected calls write no execution
   row and no backend request; search/describe write no execution row; a successful Code Mode read
   writes exactly one row with the right channel and execution id; no listener, child process,
   dynamic import, or write path is added.

### 3.3 Test suites and what each can prove

| Suite | Path | Proves |
|---|---|---|
| Domain derivation | `services/tools/tests/test_domains.py` | slug, source, collision, cap, membership |
| Publication domains | `services/tools/tests/test_publication_domains.py` | persistence, metadata, filter, scope refusal |
| MCP stdio baseline | `services/tools/tests/test_mcp_stdio.py` | identity, access, disable, restart, wire shape |
| Gateway unit | `services/tools/tests/test_mcp_gateway.py` | ordering, grouping, meta validation, fail-closed read check |
| Gateway stdio | `services/tools/tests/test_mcp_gateway_stdio.py` | real subprocess list/search/describe/invoke, flags, audit |
| Authorization matrix | `services/tools/tests/test_authorization_matrix.py` | 20 MCP row cases, 6 pre-existing BE backend-admin tests, 1 coverage-table guard = 27 |
| Migration/publication compatibility | `services/tools/tests/test_migrations.py`, `test_publication.py`, `test_production.py` | additive migration, old rows, publication behavior |
| Agent catalog | `services/agent/tests/unit/adapters/test_tools_catalog.py` | `domain`/`domains` parsing, config load |
| Agent reads/search | `services/agent/tests/unit/agent/test_tool_search.py`, `test_reads.py` | flag-off identity, ranking, cap, find, focus, lookup |
| Agent loop/planner/prompt | `services/agent/tests/unit/agent/test_loop.py`, `test_planner.py`, `test_prompt_framing.py` | gates, move dispatch, prompt framing |
| Agent contracts/config | `services/agent/tests/unit/contracts/test_tools.py`, `tests/unit/test_config.py`, `tests/unit/test_docker_files.py` | schema, flag wiring, deployment config |

Known baseline, to be re-measured and classified:

- tools full suite: `837 passed, 1 failed` in 13m21s **when `D:\target-system` is present**; the
  failure is the pre-existing route-count drift (25 detected, 23 expected). If the clone is absent,
  the expected result is `837 passed, 1 skipped`; record which case occurred.
- gateway unit: 35; gateway stdio: 20; authorization matrix: 27 (composition above).
- agent full suite: `4307 passed, 1 failed`; the failure is the pre-existing wording check in a V5
  report. The agent test scans tracked files, so a newly tracked plan or report can change its
  file/line; keep both untracked.
- Two known failures total, one per suite, both recorded as pre-existing in the phase plan. The
  review reproduces them at HEAD and, if feasible, at `c1fb4d5`; otherwise it labels them "inherited,
  not independently proven at the base commit."

## 4. Metrics with numbers

Every claim in the final report must cite one of these metrics or be labelled "not measured". Test
counts alone are not evidence of correctness.

| Id | Metric | Definition and command | How it is judged |
|---|---|---|---|
| M1 | Full-suite result | `pytest -q` in both services; counts, runtime, failure classification | all failures explained; no new failure |
| M2 | Focused-suite result | the MCP/domain/agent suites in §3.3, run explicitly | all pass or each failure traced |
| M3 | Repeatability | run the stdio suites twice and the auth matrix once; log each run separately | identical outcomes; a differing run triggers two reruns and is reported as a flake or defect, never averaged |
| M4 | Optional coverage | if `pytest-cov` is importable, focused runs only for `tools_service` and `agent_service`; parent-process only | report actual numbers and the subprocess blind spot; never verdict-bearing |
| M5 | Claim/evidence matrix | pre-registered claims: contract clause, criticality, test(s), witness, evidence level, status | every critical claim has E3 for a top verdict; gaps listed |
| M6 | Attack matrix | attack -> existing test -> observed outcome -> negative control; not a count | every named attack is covered, failed, or explicitly unmeasured |
| M7 | Compatibility pins | flag-off shortlist/menu/prompt differential against `c1fb4d5`, old CLI with no flags, both example configs load | pinned by output comparison, not prose |
| M9 | Docs/claim consistency | for each claim cited by the verdict, confirm the named doc agrees | no cited claim contradicts the code/docs |
| M10 | Test-quality inspection | inspect every test cited for a critical claim; sample the rest | no tautology, shared-state leak, or over-mocking that would hide a regression |
| M11 | Negative control | remove/disable the guard in a temporary copy and show the cited assertion fails | required for every E3 claim |

**Coverage fallback:** `pytest-cov` is not installed in either venv. Installing it is a review-only
venv change (no dependency or lockfile edit). If it is not approved or cannot be installed, M4 is
reported as "not measured" and no coverage claim is made. Coverage of the spawned MCP subprocess is
not visible to the parent process; the in-process gateway/auth tests carry those branches.

**What the counts do not prove.** A green suite proves the tested cases, not the absence of defects.
The report must place this statement next to the numbers table and must not turn a total into a
reliability percentage.

## 5. Reliability rubric

### 5.1 Evidence levels

| Level | Evidence |
|---|---|
| E3 | a deterministic test **plus** an independent witness **plus** a negative control; the test would fail if the contract regressed |
| E2 | a deterministic test that would fail if the contract regressed, without an independent witness or negative control |
| E1 | manual check, prose, or a test that does not observe the contract |
| E0 | no usable evidence |

**Witness independence.** A witness must be outside the code path under test: a backend request
counter/log, a separate database query after the call, a second identity or process, or an OS log. A
fake service's recorded call list is not independent. Security claims must cite a real-service or
real-stdio path for E3; a fake-service-only test is capped at E2.

**Negative control.** For every E3 claim, disable or remove the guard in a temporary copy or via a
monkeypatch and show the cited assertion fails. Do not edit the frozen tree.

### 5.2 Claim status

Each pre-registered claim has exactly one status:

- **pass E1-E3**: observed by evidence at that level;
- **fail**: a test or inspection reproduced a contract violation; it is a blocker;
- **not measured**: no usable evidence exists; it scores as E0 and is named in the report's scope
  section;
- **out of scope**: excluded by §2 and never counted for or against the verdict.

A fail is not E0: it is a reproduced defect. Any fail caps the verdict at "conditionally reliable"
at best; a critical fail caps it at "not demonstrated."

### 5.3 Dimensions and scoring

A dimension scores the **lowest** evidence level among its in-scope claims (weakest link), and the
report names the claim that set the floor. The pre-registered claim set is in the report appendix.

| Dimension | Critical? | Claims |
|---|---|---|
| Contract correctness | yes | list/call/domain/meta/agent behaviours match the documented contract |
| Security and authorization | yes | fixed identity, publication re-check, no scope widening, read-only Code Mode fail-closed, no new listener/process/write path/dynamic import |
| Data integrity and audit | yes | rejected calls write no row/request; successful invoke writes exactly one row with the right channel/id; search/describe write none; no partial write |
| Failure handling, recovery, idempotency | yes | disabled/missing/corrupt inputs, backend 500/timeout, `outcome_unknown`, safe retry, duplicate suppression, DB lock, artifact changed between list and invoke |
| Concurrency and request isolation | yes | concurrent list/search/describe/invoke on one gateway; disable during a call; no cross-request snapshot or scope leak |
| Backward compatibility and rollback | yes | default-off behavior, old CLI/config/rows, flags enabled then disabled, additive migration, backfill reversible/ignorable |
| Test adequacy | no | assertions, negative controls, determinism, coverage limits, no tautologies |
| Operability | no | logs, config, audit channel, startup failure messages |

### 5.4 Verdict

| Condition | Verdict |
|---|---|
| Every critical dimension at least E2, every critical claim E3, no critical fail, no blocker | **no critical reliability defect demonstrated in the tested local opt-in configuration** |
| Any critical dimension E1, any critical claim without an independent witness or negative control, or any non-critical fail, with no critical fail | **conditionally reliable with named gaps** (list every gap) |
| Any critical dimension E0, or any critical claim **fail** | **not demonstrated** |

Non-critical E0/E1 findings never upgrade the verdict; they are listed as residual risks. The report
must state the weakest critical claim, the evidence behind it, the exact flags/environment tested,
and the not-measured list. It must not use a single aggregate score to hide a weak dimension.

### 5.5 Pre-registration and stop rule

- Phase 1 freezes the claim set, one claim per contract clause or failure mode, with criticality.
  Post-hoc additions or removals are reported with a rationale. A critical claim cannot move out of
  scope without a written justification tied to §2 and user approval.
- Stop collecting once M1 is clean-or-explained, M2 is green, M5/M6/M7 are complete, and M10/M11 cover
  every E3 claim. M3/M4 are optional; they never upgrade the verdict.

## 6. Method

| Phase | Work | Output | Estimate |
|---|---|---|---|
| 0 | Freeze: verify HEAD/tree, record environment and known untracked files, create the artifact directory | baseline note | 10 min |
| 1 | Inventory every changed file; pre-register claims; build the static attack, compatibility, and docs maps | M5/M6/M7/M9 drafts | 30 min |
| 2 | Run both full suites concurrently; classify failures; check the base commit where feasible | M1, failure labels | 45 min |
| 3 | Run focused suites; repeat the stdio suites twice; log each run | M2, M3 | 20 min |
| 4 | Optional focused coverage; inspect every critical-claim test | M4, M10 | 30 min |
| 5 | EGM execution lenses: design, codebase-details, implementation-readiness, inventive-catalyst | findings | 30-45 min |
| 6 | Targeted fault injection for named gaps; negative controls for E3 claims | M6, M11 | 30 min |
| 7 | Synthesize the report; draft pass with design, structural, comprehension | final report | 45 min |

Total: roughly 4 to 4.5 hours wall clock. Long runs happen in the background; no push.

### 6.1 Artifacts and logging

```powershell
$ARTIFACTS = Join-Path $env:TEMP ("ticket-easy-mcp-review-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force $ARTIFACTS | Out-Null
```

Record in `$ARTIFACTS\baseline.txt`: UTC start, `git rev-parse HEAD`, `git rev-parse HEAD^{tree}`,
`python --version`, `pytest --version`, `pip freeze` hash, OS build, locale, timezone, and the
`git status --short` snapshot. Pipe every pytest/git command through `Tee-Object` to a named log and
print `run=<name> exit=$LASTEXITCODE`.

Failure labels: `pre-existing` (reproduced at `c1fb4d5`), `environment` (external fixture/tool state),
`flaky` (differs across repeats), `new` (none of the above).

### 6.2 Commands

```powershell
# repository root
git status --short
git log -1 --oneline
git rev-parse HEAD HEAD^{tree}
git diff --name-only c1fb4d5..c1483cb
git diff --stat c1fb4d5..c1483cb
```

```powershell
# services/tools
.venv\Scripts\python.exe -m pytest -q 2>&1 | Tee-Object "$ARTIFACTS\tools-full.log"
.venv\Scripts\python.exe -m pytest -q tests/test_domains.py tests/test_publication_domains.py tests/test_mcp_gateway.py tests/test_mcp_gateway_stdio.py tests/test_mcp_stdio.py tests/test_authorization_matrix.py 2>&1 | Tee-Object "$ARTIFACTS\tools-focused.log"
```

```powershell
# services/agent
.venv\Scripts\python.exe -m pytest -q 2>&1 | Tee-Object "$ARTIFACTS\agent-full.log"
.venv\Scripts\python.exe -m pytest -q tests/unit/adapters/test_tools_catalog.py tests/unit/agent/test_tool_search.py tests/unit/agent/test_reads.py tests/unit/agent/test_loop.py tests/unit/agent/test_planner.py tests/unit/agent/test_prompt_framing.py tests/unit/contracts/test_tools.py tests/unit/test_config.py tests/unit/test_docker_files.py 2>&1 | Tee-Object "$ARTIFACTS\agent-focused.log"
```

```powershell
# services/tools: repeatability, two stdio runs plus one auth run, each logged separately
1..2 | ForEach-Object {
  .venv\Scripts\python.exe -m pytest -q tests/test_mcp_gateway_stdio.py tests/test_mcp_stdio.py 2>&1 | Tee-Object "$ARTIFACTS\stdio-run-$_.log"
  Write-Output "run=stdio-$_ exit=$LASTEXITCODE"
}
.venv\Scripts\python.exe -m pytest -q tests/test_authorization_matrix.py 2>&1 | Tee-Object "$ARTIFACTS\auth-run.log"
```

```powershell
# services/tools: optional focused coverage, only if approved
.venv\Scripts\python.exe -m pip install pytest-cov
.venv\Scripts\python.exe -m pytest -q tests/test_mcp_gateway.py tests/test_mcp_gateway_stdio.py tests/test_authorization_matrix.py --cov=tools_service --cov-branch --cov-report=term-missing --cov-report=json:$ARTIFACTS\tools-coverage.json 2>&1 | Tee-Object "$ARTIFACTS\tools-coverage.log"
```

```powershell
# services/agent: optional focused coverage, only if approved
.venv\Scripts\python.exe -m pip install pytest-cov
.venv\Scripts\python.exe -m pytest -q tests/unit/agent/test_tool_search.py tests/unit/agent/test_reads.py tests/unit/adapters/test_tools_catalog.py --cov=agent_service --cov-branch --cov-report=term-missing --cov-report=json:$ARTIFACTS\agent-coverage.json 2>&1 | Tee-Object "$ARTIFACTS\agent-coverage.log"
```

### 6.3 Base-commit check

If a base check is feasible, create a throwaway worktree under `$ARTIFACTS\base` at `c1fb4d5`, run
the two known failing tests with the existing venv and `PYTHONPATH` pointing at that worktree, record
the result, then remove the worktree. If not feasible, label both failures "inherited, not
independently proven at the base commit" and do not claim more.

### 6.4 Temporary scripts

Any fault-injection or negative-control script lives under `$ARTIFACTS`, never under the repository.
Run it with an explicit path and `PYTHONPATH`; do not let it dirty the frozen tree.

## 7. EGM plan review record (2026-12-03)

Two rounds of read-only lenses reviewed this plan. Round 1 completed `egm-structural` and
`egm-comprehension`; the other five hit the provider usage limit. Round 2 completed all five retries.
The findings below were folded into this revision.

| Lens | Key findings folded |
|---|---|
| `egm-structural` | scope contradiction on Code Mode; lens-count drift; unassigned M5/M7/M9; schedule arithmetic; missing approval gate; conditional acceptance criterion; prompt-framing suite path |
| `egm-comprehension` | no verdict-to-decision mapping; undefined dimension aggregation; unclear fail/not-measured/out-of-scope; undefined terms and contract sources; lens count; command working directories; freeze fallback |
| `egm-design` | E3 could be earned by same-path witnesses; verdict was a tautology; missing data-integrity, recovery, concurrency, rollback dimensions; status incoherence; mutable gateway registry; counts overclaim; pre-registration |
| `egm-codebase-details` | omitted changed surfaces and suites; coverage only measured tools; mixed path roots; additive V5 row scope; conditional target-system failure; auth-matrix composition |
| `egm-implementation-readiness` | coverage blind to agent and subprocess; repeat loop omitted `test_mcp_stdio.py`; no artifact/log capture; known failures not proven at base; unmeasured agent runtime; sequential lenses; repo-relative paths |
| `egm-zoom-out` | coverage and 3x repeats are low-value; too many reviewer passes; estimate incomplete; fold runtime into M1; delete duplicate fault-injection phase; run full suites concurrently; add a stop rule |
| `egm-inventive-catalyst` | fake-service evidence cannot carry E3; M7 is not a differential test; post-write failure untested; gateway concurrency; absent artifact SHA fails open; list-vs-invoke name resolution; punctuation-only domain; pagination consistency |

**Gate:** execution starts only when the user explicitly approves this plan after this review record
and §13 are answered. Silence, elapsed time, or a missing tool is not approval.

## 8. EGM review of the system (execution lenses)

After approval, four read-only execution lenses review the implementation and tests per surface:

| Lens | Focus |
|---|---|
| design | Does the test set prove the reliability claim, or only exercise happy paths? |
| codebase-details | File/test/doc consistency; shared-state or fixture hazards; drift from the plan |
| implementation-readiness | Reproducibility of the numbers; missing prerequisites; false confidence in commands |
| inventive-catalyst | Missed adversarial cases, forged inputs, failure sequencing, concurrency, rollback |

A draft-report pass uses `egm-design`, `egm-structural`, and `egm-comprehension` to audit the verdict
against the evidence and the report for structure and reproducibility. Lenses run one at a time;
wait for each report before starting the next. Findings are inputs to M5/M6, not edits to code.

## 9. Report format

`Docs/reports/mcp-reliability-review.md` (new file; do not edit the delivered V5 reports):

1. Review point, frozen tree, environment, scope, and what was not measured.
2. Numbers table: every suite, counts, runtime, failure classification, repeat runs, optional
   coverage, and "what the counts do not prove".
3. Pre-registered claim/evidence matrix by dimension, with evidence level, witness, negative
   control, and status.
4. Attack matrix: attack, test, observed outcome, negative control, gap.
5. Findings: blocker/major/minor, each with file/test references and impact.
6. Residual risk register, including accepted risks and owner action.
7. Verdict and decision-matrix recommendation: one of the §5.4 phrases, the weakest critical claim,
   the tested flags/environment, and the confidence limits.
8. Reproduction appendix: commands, environment fingerprint, and raw-log location outside the repo.

## 10. Acceptance criteria for the review itself

- Every changed file is mapped to a surface, contract, and test.
- Every in-scope surface has a contract, a failure-mode list, and at least one cited test.
- Every number in the report has a command or file source, a timestamp, and a captured log.
- The known baseline failures are reproduced and classified, or labelled inherited with the reason.
- Every critical claim has an independent witness and a negative control before it is called E3.
- The verdict names what is reliable, under which flags/environment, and what remains unverified.
- No code, config, lockfile, or delivered report is changed unless the user authorizes fixes under
  §13 question 3; otherwise any defect is recorded, not fixed silently.
- The plan and draft report have been reviewed by the EGM lenses named in §7 and §8.

## 11. Risks and limits

- Passing tests prove only the cases tested; counts are not a reliability percentage.
- Coverage measures execution, not assertion quality; the spawned MCP subprocess is outside parent
  coverage, so those branches rely on the in-process tests and inspection.
- The stdio tests spawn real subprocesses; two runs observe flake, they do not prove its absence.
- One known failure per suite is recorded; the tools failure is conditional on the external
  `D:\target-system` clone and may become a skip or change shape.
- The gateway holds one mutable registry per process. If the MCP server dispatches concurrently,
  requests may observe each other's snapshot; this is a review target, not an assumed non-issue.
- A missing `artifact_sha256`, duplicate tool names, punctuation-only domain filters, and page
  changes between search calls are named attack cases; the review must record them as pass, fail,
  or unmeasured.
- No remote transport, live tenant, real provider, external client, or load test is in scope, so the
  verdict is limited to the documented local, opt-in configuration.
- The review itself adds untracked files; it must not stage or commit them during execution.

## 12. Schedule

Roughly 4 to 4.5 hours wall clock: ~10 minutes freeze, ~30 inventory, ~45 full suites, ~20 focused
and repeats, ~30 optional coverage/test quality, ~30-45 execution lenses, ~30 fault injection and
negative controls, ~45 synthesis and draft review. If the optional coverage and two repeat runs are
dropped, the floor is about 3 hours; the report must say which optional evidence was skipped.

## 13. Decisions (approved 2026-12-03)

1. **Coverage: skipped.** `pytest-cov` is not installed and M4 is reported as "not measured"; no
   coverage claim is made and no venv is modified.
2. **Report path: `Docs/reports/mcp-reliability-review.md`.**
3. **Findings only.** The review records defects with evidence and applies no code, config, or
   lockfile changes.
4. **Review point: `c1483cb`.** Abort and ask if HEAD or the tree hash differs.
