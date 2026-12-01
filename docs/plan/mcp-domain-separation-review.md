# Review: domain-aware MCP servers behind a gateway

Six review lenses over `mcp-domain-separation-concepts.md` and `mcp-domain-separation.md`.
Reviewer: the planning session itself, in-session, against the source tree.

## Why this file exists

The six EGM reviewer sub-agents (`egm-design`, `egm-codebase-details`, `egm-zoom-out`,
`egm-comprehension`, `egm-implementation-readiness`, `egm-structural`) were launched twice. Every run
ended with the provider's free-usage limit before producing a report:

```
Free usage limit reached. Connect a provider or subscribe to OpenCode Go to keep going, or switch models.
```

That is an account quota on the reviewer model, not a defect in the documents or the prompts. To
avoid blocking the plan, the same six lenses were run in this session and the findings are recorded
here. They are first-party findings, not independent review; §8 of the concepts document says so.

The queue in `mcp-domain-separation-review-queue.json` records the sub-agent attempts so the same
lenses can be re-run for independent confirmation when the quota resets, without redoing work. That
file is local working state and is intentionally not committed.

Severity: **blocker** = must resolve before phase 2; **should-fix** = resolve before the phase that
touches it; **consider** = judgement call; **nit** = wording.

---

## 1. Design lens

**D1 (should-fix) - no fallback when `_meta.tools.domain` is absent.** The agent learns domains from
`_meta.tools`. A client served by an older tools-service build gets no `domain` key, so
`ToolSpec.domain` is empty, the +8 domain score never fires, and `FocusDomain` has no domains to
offer. The plan must state the fallback: `general` for the whole list, and a `domains` summary
derived from the tool entries rather than assumed present. Location: plan §5.1, §5.4.

**D2 (should-fix) - `--domain` combined with `--code-mode` is unspecified.** Does `search_tools` on
an `--domain orders` process see only orders, or everything? Decide and state: the process scope
wins; `describe_tool`/`invoke_tool` for a name outside the scope answer `not_in_this_domain`, a
distinct reason from `not_published`, so an operator can tell a typo from a scope. Location: plan
§4.4, §4.5.

**D3 (consider) - only the primary domain is persisted, but membership is recomputed.** `domain_id`
is stable across an area rename, but `domains` (all) is recomputed at read time. So `--domain
support` can stop listing a publication even though no publication changed. That is a change in
*selectability*, not just labelling, and the plan's stability argument does not cover it. Either
persist the full `domains` JSON (cheap, same migration) or state plainly that membership follows the
current artifact. Location: plan §3.1, §4.1.

**D4 (should-fix) - a cut tool is invisible unless the model knows to search.** The ranked shortlist
can drop a read the planner would have picked; the only recovery is a prompt bullet telling it to
search. Models do not search for what they cannot see. Add the domain summary line (domain, label,
tool count) to the *phase 3* menu, not to the optional §5.9 work, so every domain is at least
visible when its tools are cut. Location: plan §5.3, §5.4.

**D5 (blocker, security) - `read_only_hint` must be server-derived, never caller-supplied.** The
Code Mode `invoke_tool` gate relies on `annotations.read_only_hint`. Confirmed: `publishing.tool`
computes `read_only_hint=not writes` from the artifact's step effects, so it is trustworthy in this
system. The plan must say the gateway uses *that* value and ignores any annotation the caller sends,
and must test a forged `_meta`/annotation. Location: plan §4.4 ("invoke_tool"), §8.4.

**D6 (consider) - `DomainRegistry.reload()` per request.** Each `tools/list` and each meta-call
re-reads publications and artifacts. Correct for freshness, but a meta-tool client can call
`search_tools` many times per turn. The per-request memo bounds one call, not a turn. Accept it, and
state the bound, or add a 1-2 second memo scoped to one request id. Location: plan §4.4.

**D7 (consider) - domain-scoped menu versus the user's sub-agent question.** Fork 6 answers it:
deterministic routing (G1) now, a read-only model specialist (G2) only against measured failure, and
never a specialist that runs tools (G3). The costs quoted there are real: one extra model call
against a 5-move, 20-second budget (`agent_max_moves=5`, `agent_turn_timeout_s=20` in
`config.py`). Keep it deferred. Location: concepts Fork 6 / Option G, plan §5.9, §14.8.

## 2. Codebase-details lens

Checked against the tree; these are the claims that held and the one place to be precise.

**C1 (confirmed) - `publishing.tool(pub, content)`.** `pub` is a dict at every call site (`Store.all`
/ `Store.one` return `dict(row)`), so `pub.get("domain_id")` is safe. The description construction
and `meta=dict(...)` are as the plan describes (`services/tools/tools_service/publishing.py:269`).

**C2 (confirmed) - there are two publication INSERTs, and the plan covers both.**
`services/tools/tools_service/services/publication.py:107` (sandbox / Live Demo `publish`) and
`services/tools/tools_service/services/promotion.py:140` (production). Both column lists must gain
`domain_id`, or the persisted value is only written on one path. Plan §4.2.3 and §4.8 cover them;
keep them in the same commit so a test cannot pass on one path and miss the other.

**C3 (confirmed) - `check_publication` already loads the artifact.** `publication.py:126` calls
`building.artifact(row["artifact_id"])` and returns its content. `published_tools` should reuse that
dict for domain derivation instead of loading it twice; the plan says so (§4.2.2).

**C4 (confirmed) - `spec_areas` shape and selection.** `content["areas"]` entries carry `id`, `name`,
`group_keys`, `operation_ids`, `counts`; `selected` is a JSON list of area ids; `included_ids` is
already computed from it (`services/tools/tools_service/services/discovery.py:231-247`). Derivation
must use the saved names via `group_keys` and honour a non-empty `selected`; the plan does
(§4.1). The worked example's `group_keys` field is real (`areas.py:77`, `:109`).

**C5 (should-fix) - migration test detail.** `services/tools/tests/test_migrations.py:57` asserts the
migration numbers are `range(1, len(MIGRATIONS) + 1)`, so appending 11 is fine. Add a test that
builds a version-10 database, runs `migrate`, and asserts `domain_id` exists and old rows are `NULL`.
A code rollback with migration 11 applied is safe: the column is nullable and every INSERT lists its
columns explicitly. Say that in the rollback section.

**C6 (nit) - future specialist role.** `config.ROLES` (`config.py:79`) is a closed tuple; a G2
specialist would add a role there and a line to the root `.env.example`, which
`tests/unit/test_docker_files.py` enforces. Not needed now; noted so the seam is honest.

**C7 (confirmed) - `Deps` defaults.** `Deps` fields after `capabilities` have defaults
(`turn/context.py:141-155`), so `tool_search: bool = False` at the end is safe.

## 3. Zoom-out lens

**Z1 (should-fix) - Code Mode is a third of the surface with no consumer.** The plan itself says the
agent will not enable `--code-mode`, and that the meta-tools target "a separate client that cannot
hold the full list" which does not exist yet. `--code-mode`, the gateway module, three meta-tools,
their schemas, their authorization rows and their tests are therefore speculative. Split them into
their own optional phase (or a follow-up plan) and ship domains, `_meta`, `--domain`, and the
agent-side menu/search first. Nothing in the core value depends on Code Mode.

**Z2 (consider) - ranked shortlist is only justified with search.** Today every read tool stays in
the menu. Capping at 10 is a regression unless the search move ships in the same phase. The plan
pairs them; keep that pairing non-negotiable, and consider shipping the search move on its own first
(it is useful even when the menu is not capped).

**Z3 (keep) - persisted `domain_id`.** It earns its place as the SQL filter for `--domain` and for
list performance. Do not add a domain table: the label is derived, not owned.

**Z4 (consider) - phase count.** Nine phases is heavy for this change. The value is phases 2, 3, 6,
7 and 8. Merge the gateway and Code Mode phases if Code Mode is kept; otherwise drop the Code Mode
phase entirely and the plan is six phases.

## 4. Comprehension lens

**K1 (should-fix) - two different things are called `search_tools`.** The MCP meta-tool and the agent
move share a name but share no code path. A reader will assume the agent calls the meta-tool. Rename
the agent move to `FindTools` / `find_tools`; keep `search_tools` for the MCP tool, where the name is
conventional.

**K2 (should-fix) - "domain" is overloaded.** It means (a) the derived label persisted on a
publication, (b) the value accepted by `--domain`, and (c) the set of tools a menu shows. Add three
lines to the glossary distinguishing them, and use "domain scope" for (c).

**K3 (should-fix) - the concepts document's "recommended shape" does not mention the domain-scoped
menu.** Fork 6 and Option G were added after §6 was written. Add one paragraph to §6 saying the
agent-side plan is: domain metadata in the menu, optional ranked shortlist, optional domain scope.

**K4 (nit) - §5.9 is optional but sits among required file-by-file sections.** It is labelled
optional; consider moving it under §14 as a deferred option so a reader does not implement it by
default.

## 5. Implementation-readiness lens

**R1 (blocker) - no test proves the pair works.** The whole design rests on: a read tool cut by the
shortlist is still findable by search, and a `LookUp` on the found name succeeds. Add an end-to-end
agent test with more than `SHORTLIST_OVER` tools where (a) the menu omits tool X, (b) `find_tools`
returns X, (c) the next move looks up X and the real check path passes. Without it, the cap is a
silent regression.

**R2 (should-fix) - flags truth table.** Three switches (`--domain`, `--code-mode`,
`AGENT_TOOL_SEARCH`) have nine combinations and the plan describes them in prose. Add a table: for
each combination, what `tools/list` returns, what `tools/call` accepts, and what the agent menu
shows. Location: plan §6.

**R3 (should-fix) - acceptance criteria need numbers.** "Lists 30 tools without `--domain` and 10
with" is testable; "the menu is smaller" is not. Give each criterion a concrete input and a
concrete expected count. Location: plan §12.

**R4 (confirmed) - the fake MCP server needs the new keys.** `services/agent/tests/fake_tools_mcp.py`
serves the catalog tests; it must gain `domain` in `_meta.tools` and, if a gateway meta-tool test is
added, fixed handlers. Never start the real tools service from an agent test. Plan §5.8 covers it.

**R5 (should-fix) - rollback section should name the database state.** Rolling back the code while
migration 11 is applied leaves a nullable column and no behavior change; rolling back the migration
would require a downgrade the migration framework does not have. State that rollback is code-only
and the column stays. Location: plan §10.3.

## 6. Structural lens

**S1 (should-fix) - review status must be honest.** Concepts §8 currently says only
`egm-inventive-catalyst` ran. After this file, it should say: one lens completed as a sub-agent, six
were run in-session and are recorded in this file, and six sub-agent runs are queued for independent
confirmation.

**S2 (consider) - duplication between the two documents.** Fork 6/Option G (concepts) and §5.9/§14.8
(plan) overlap by design; keep the concepts version as the rationale and the plan version as the
mechanism, and cross-reference rather than restating costs twice.

**S3 (nit) - phase list needs a one-screen table.** §11 runs for pages; a table of phase, files,
flag, commit message at the top would let a reader see the shape before the detail.

**S4 (nit) - the plan has three compatibility sections** (§4.10, §6.2, §8.8). They cover different
things (shims, config, tests); add one sentence to each naming the other two so a reader does not
think they conflict.

---

## 7. Structural lens (independent)

This lens did complete as a sub-agent on the retry. It found six blockers, all applied:

1. the knowledge decision had three statuses (decided, open, not planned);
2. G1/`FocusDomain` was committed but no phase owned it;
3. two numbering systems (rollout stages 0-8 and phases 0-9) competed;
4. "open" decisions were already implemented by default with no status;
5. the plan did not carry its own review status, and stage 0 gated only on plan approval;
6. the concepts document still described `spec_areas.content` as a bare list.

Applied majors: the malformed §14.7, the wrong "section 5" cross-reference, phase file lists that
omitted required tests, phase 6 depending on phase 7's prompt edit, the "every phase" rule being
false for phases 0/1/9, CLI ownership split across phases, observability events with no owner,
the `domain_source` enum missing `stored`, `DomainInfo.meta()` being confused with the wire object,
"two changes" that were three, `FocusDomain` using the wrong base model, missing error-table rows,
and read-only composition missing from the deferred list.

Declined, with reason:

- **Options before decisions (finding 9).** The concepts document deliberately states the decision
  first, then the evidence; a reader under time pressure gets the answer, and the option section is
  the detail. Reordering would bury the outcome.
- **A single consolidated decision register with IDs (finding 11).** The plan's §14 now carries
  status, alternative, rationale, and owning phase per decision, which is the same information
  without a second artifact to drift.
- **Splitting the G column into G1/G2/G3 (finding 10).** The table is a rough comparison; the
  footnote already separates the variants, and three columns would overstate the precision.
- **Section-boundary purity (finding 7).** Both documents are read by implementers, so the plan
  keeps the security analysis it needs. Cross-references already point at the concepts document for
  the rationale.

## Verdict

The architecture is sound and matches the constraints: one process, derived domains, publication as
the boundary, everything opt-in. The blockers are not architectural; they are execution details that
would otherwise be discovered during implementation:

1. D5 - make the read-only gate explicitly server-derived and test a forgery.
2. R1 - test the shortlist-cut / search-recover / lookup-succeeds path end to end.
3. Z1 - decide whether Code Mode ships now at all. If not, the plan loses a third of its surface and
   two phases.

Applying D1-D4, K1-K3, R2-R3 and S1 is a small edit pass over both documents. Nothing here reopens
the fork answers in the concepts document.

## Disposition

Applied to the documents in this same session:

| Finding | Disposition |
|---|---|
| D1 domain fallback | `general` fallback and `domains_of()` specified (plan §5.3, §5.4) |
| D2 `--domain` x `--code-mode` | scope-wins rule and truth table (plan §4.5, §6.1) |
| D3 membership drift | stated in plan §14.1 as an accepted consequence |
| D4 cut domain invisible | `AgentView.domains` is built from the published list, not the shortlist (plan §5.3, §5.4) |
| D5 read-only hint source | server-derived only, forgery test added (plan §4.4, §13.6) |
| D6 per-request reload | accepted; per-request memo documented (plan §4.1, §4.4) |
| D7 sub-agent question | Fork 6, Option G, plan §5.9 and §14.8 |
| C5 migration test | v10-to-v11 test and code-only rollback stated (plan §8.1, §10.3) |
| Z1 Code Mode split | raised as open decision 14.9, default "ship last" |
| K1 naming | agent move renamed `SearchTools` -> `FindTools` / `find_tools` throughout |
| K2 "domain" overload | glossary distinguishes label, value, scope (concepts §10) |
| K3 recommended shape | agent-side layer added to concepts §6 |
| R1 end-to-end test | `test_search_then_lookup_runs_the_read` named (plan §8.6) |
| R5 rollback database state | already stated in plan §10.3; the v10-to-v11 test row was added to §8.1 |
| R2 flags truth table | added (plan §6.1) |
| R3 acceptance numbers | counts and exact-list assertions added (plan §13) |
| S1 review status | concepts §8 now names this file and the queue |

Not applied, deliberately:

- D3 persist-the-list alternative: left as the explicit alternative in §14.1, because the choice is
  the user's.
- Z1 dropping Code Mode: left as open decision 14.9, because it changes the phase list the user
  approves.
- Z4 phase merging: same reason; the phase list is the user's to approve.

