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

## 8. Design lens (independent, attempt 2)

The design reviewer completed on the second attempt. It read both documents, the five requested
source files, and the phase-2 code that appeared while it was running. Its findings:

**Blockers it named**

1. **`domain_source` was contradictory.** The implementation returned `stored` for every persisted
   row, while the tests and the plan's example expect `areas`/`tags`. Fixed in the implementation
   before this report was filed: when the artifact is available, `for_publication` reports the
   derivation source and uses `stored` only when the slug is all that can be read back.
2. **`find_tools` does not return the input schema**, so a planner that finds a cut read tool still
   cannot build valid `LookUp` arguments. Valid and not yet addressed: the result needs at least the
   required field names, and the end-to-end test must build arguments from the search result alone.
3. **The documents' status was stale** ("no code changed") while phase 2 existed in the tree. True
   at the time of reading; the plan status is updated when phase 2 is committed.

**Should-fix it named, all accepted for the plan text**

- Flag-off prompt is not byte-identical (`tool_search`/`domains` keys are always added), and adding
  `ToolMenuEntry.domain` does not make `planner.user_prompt` show it.
- One `AGENT_TOOL_SEARCH` flag spans phases 6 and 7, so flag-on after phase 6 would rank without a
  search fallback. Either split the flag or document phase 6+7 as one deployable unit.
- Arabic-only labels collapse to `general` and lose the Unicode label; `for_content` pairs
  `names[0]` with `slugs[0]` after skipping empty slugs.
- `search_tools(domain=...)` must be intersected with the process scope (`--domain` wins), and the
  empty-query enumeration claim needs a cursor or weaker wording.
- `--domain` reduces payload, not database or artifact work, until the backfill/ SQL fast path.
- The two scorers have different weights; extract one helper or document and test parity.
- `domains_of()` returns names only, but the plan claims it shows "three tools".
- The read-only gate trusts `effect` classification; add a method/effect conservative check and say
  Code Mode is a guardrail, not a boundary against native calls.
- A `--domain` typo is indistinguishable from an empty publication set; warn when other domains
  exist.
- The flag is global, so per-tenant staging is impossible; state the blast radius as accepted.
- The primary domain depends on step order; define a stable rule or accept republish relabeling.
- `find_tools` output can be cut by `MAX_RESULT_SHOWN = 1200`; cap descriptions and signal
  truncation.
- `find_tools.query` may persist customer text in `agent_steps` while the gateway refuses to log
  query text.

**Nits** included the four-switch count, the `publishing.py` line reference (now 293), the
`test_ranked_shortlist_caps_reads_at_ten` name, the example config missing `--domain`, and a
redundant "plus meta" in `describe_tool`.

No finding reopens the gateway shape or the trust boundary. The two that must be closed before the
agent phases are the `find_tools` schema gap and the single-flag rollout.

## Verdict

The architecture is sound and matches the constraints: one process, derived domains, publication as
the boundary, everything opt-in. The blockers are not architectural; they are execution details that
would otherwise be discovered during implementation:

1. D5 - make the read-only gate explicitly server-derived and test a forgery.
2. R1 - test the shortlist-cut / search-recover / lookup-succeeds path end to end.
3. Z1 - decide whether Code Mode ships now at all. If not, the plan loses a third of its surface and
   two phases.

The independent design lens adds two agent-side blockers (see §8): `find_tools` must return enough to
call the tool, and the flag must not be enabled between phases 6 and 7.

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

## 9. Codebase-details lens (independent, attempt 2)

The reviewer verified the documents' factual claims against the tree and reported only real
discrepancies. Its central observation is that phase 2 already exists on disk while both documents
still say "no code has been changed"; every item below follows from that.

**Blockers**

1. **The status lines are stale.** `mcp-domain-separation-concepts.md:3` and
   `mcp-domain-separation.md:3-5` say no code has changed, but `domains.py`, migration 11, the
   `domain_id` insert on both paths, the four `_meta.tools` keys, the filters and the phase-2 tests
   are all in the working tree.
2. **Concepts §2.3/§2.5 describe the old world.** They say the `publications` table has no domain
   column and `_meta.tools` has no domain key. Both now exist. The MCP `--domain` CLI is still
   phase 4, but the persisted label, the view keys and the `domain=` filters are present.
3. **The §15.1/§15.2 mixed-source example contradicts the code.** A tool with one saved-area step
   and one tag-only step reports `domain_source="tags"`, because any tag fallback flips the whole
   tool; the worked example says `"areas"`, and so does §4.1 step 6. The test
   `test_only_selected_areas_name_a_tool` asserts `"tags"`.

**Majors**

4. **"Default changes: none" is false for phase 2.** There is no flag: `publication_view` always
   adds the domain keys, `publishing.tool` always adds them to `_meta.tools`, and both insert paths
   always write `domain_id`. The invariant needs to be scoped to phases 4-8, or the additivity
   stated as a default change.
5. **`publication_domain_missing` was never emitted.** §11 assigns it to phase 2; `domains.py` only
   emitted merged, derivation-failed and stale. Now fixed in the implementation: `publish` and
   promotion log the event once per publication that falls back to `general`.

**Nits**

6. §4.8 prescribes passing `spec_id` explicitly on promotion; the code omits it and relies on
   `content["source"]["spec_id"]`.
7. §4.1 step 2 omits the `content["source"]["spec_id"]` branch that `_spec_id` checks first.
8. The `publishing.py:287` reference is stale; `read_only_hint` is at line 293.
9. §3.1's read-path claim is narrower than the code: `publication_view` now also loads the artifact
   of disabled rows, and the artifact-load `except` did not cover a corrupt-artifact
   `JSONDecodeError`. The exception tuple is widened to `ValueError` in the implementation.
10. §5.2 names `served()` and `call()`; the methods are `ToolCapabilities.list_tools` and
    `ToolCapabilities.call_tool`.
11. §4.1's collision rule says "first in area order"; the code uses step order.
12. §4.2 does not say that `publications(domain=...)` slug-normalizes its input like
    `DomainInfo.matches` does.

No finding reopens the architecture. Items 1-4, 6-8 and 10-12 are document corrections for the
planning session; this task is not allowed to edit the two planning documents, so they are recorded
here for the next planning pass. Items 5 and 9 are code fixes and were applied.

## 10. Zoom-out lens (independent, attempt 2)

The minimalism reviewer argues the middle layer is mostly invented by the plan and should be cut
back hard. Its blocker is the same stale-status problem the codebase lens found: the plan describes
phase 2 as future work while it is in the tree, so phase 2 could be built twice.

**Its verdicts**

- **Persisted `domain_id` plus migration and index: delete.** It argues label stability is the only
  remaining benefit and the artifact is already loaded on every list, so read-time derivation costs
  nothing. The user already decided this in §14.1 (persist one primary `domain_id`), so the
  decision stands; the reviewer's cost list (nullable read path, backfill, stale warning) is the
  accepted price of that choice.
- **`domains.py` surface: trim.** Keep one derivation function; drop `all`/`matches`/memo/backfill/CLI
  until a consumer exists. Partly in conflict with §14.1 and the `--domain` filter; the surface stays,
  but the observation is fair that nothing today consumes `backfill` except its tests.
- **Gateway, `--domain`, Code Mode: defer.** Aligns with §14.9 (Code Mode ships last, client-gated)
  and with the user's decision that phases 4 and 5 wait for a real client. The gateway extraction is
  also deferred by that decision.
- **Ranked shortlist, `FindTools`, `AGENT_TOOL_SEARCH`: delete.** Its strongest argument is that the
  current shortlist hides only writes, which are already unreachable by `look_up`, so the read cap
  creates the loss that search then recovers. That is a design question for §14.2/§14.6, not a
  factual error; it stays open.
- **Four `_meta.tools` keys: trim to one.** `domain` suffices today; `domain_label`,
  `domain_source` and `domains` have no current consumer. Recorded as a proportionality note.
- **Duplication it names:** two rankers with different weights, a third `title()` implementation in
  `publishing.tool`, a new tokenizer next to `understanding.text.normalize`, `tools.domains.example.json`
  near-copying `tools.example.json`, and `--code-mode` versus `TOOLS_MCP_CODE_MODE`. All are real
  duplication risks; the two rankers and the duplicated title helper are the ones to fix when the
  corresponding phase lands.

**Disposition:** no document edit from this task. The reviewer's "delete persisted `domain_id`" and
"delete the ranked shortlist" recommendations are design positions already settled or still open in
§14, not mistakes in the plan, and this task may not edit the planning documents. Its stale-status
blocker duplicates §9 item 1 and is fixed by the next planning pass.

## 11. Comprehension lens (independent, attempt 2)

The clarity reviewer read both documents in full plus the source anchors. Its verdict: not yet
answerable by a fresh engineer, though the reasoning and the security story hold. It names three
blockers, all of which are the same staleness and scope problems the other lenses found, and a long
list of divergences that would make two implementers build different things.

**Blockers**

1. **Both status lines are false** and the phase list presents completed phase-2 work as future work
   (identical to §9 item 1 and §10's blocker).
2. **Code Mode is both the deliverable and deferred.** §14.9 keeps phases 4-5 out of the delivered
   set, while §12 phase 5, §10.1 rollout step 5 and §13 criteria 5-6 still require it. One
   implementer builds it, another skips it, both citing the plan.
3. **§14's gate contradicts its status line.** The preamble says a phase must not start while its
   decision is unanswered; the status line says 14.2-14.6 defaults are in force. Phase 2's owning
   decisions (14.2, 14.6) are open, and phase 2 is built.

**Majors it names**

- The plan is not reviewable on its own: it has no glossary, while concepts defines `publication`,
  `area`, `intent`, `move`, `shortlist` late or not at all. `intent`, `move` and `publication view`
  are load-bearing and undefined in both.
- `domain_source="stored"` means two different things (concepts §6.2 vs plan §2.4/§4.1); the
  implementation follows the plan.
- `spec_areas.selected` restricts derivation in the plan but is omitted from the concepts algorithm.
- Slug-collision ordering is "area order" in one sentence and "step order" in another; the code uses
  step order.
- The plan's prohibitions (legacy copy, untracked artifacts, delivered ZIPs) live only in the header
  paragraph, not in §1.2, the phases or §13.10; the ZIPs are not under version control, so the
  prohibition has no identifiable target.
- Acceptance criteria assume fixtures that do not exist (a 30-tool, 3-domain stdio fixture; an
  11+ tool tenant), and criterion 8 ("the menu is exactly 10") contradicts §5.4's overflow rule.
- `find_tools` results still lack enough to build a valid `LookUp`, which criterion 8 requires
  (same as §8 blocker 2).
- Phase 6/7 flag safety is still unresolved (same as §8).
- The concepts mitigation "persist the label" contradicts the plan's "label computed, not
  persisted".
- Minor numbering/reference defects: the `publishing.py:287` reference (now 293), duplicate "5." in
  plan §4.5, §4.7/§5.8 numbering in concepts, the review table saying "A-F" when the document has
  A-G, a trailing comma in the §11 observability row, and `publication_domain_merged` missing from
  that table.

**Disposition:** no document edit from this task. Every blocker and major is a planning-document
correction, and this task is forbidden to edit those two files; they are recorded for the next
planning pass. Nothing here contradicts the direction already decided (14.1 persist one primary
`domain_id`, 14.9 Code Mode last). The two code-relevant items — the stale line reference and the
collision rule — need only documentation alignment, because the implementation already follows the
stricter reading.

## 12. Implementation-readiness lens (independent, attempt 3)

The readiness reviewer read the plan, the named code and the tests. Verdict: the design is sound but
the plan is not implementation-ready as written. It ranks two blockers and eleven majors.

**Blockers**

1. **The baseline is false; phase 2 already shipped.** Same finding as §9/§10/§11, now with the phase
   file list, the §8.3 "add one assertion" instruction and the stale `main(argv=None)` claim called
   out. The fix is a phase-2 evidence block and a re-baseline of phases 3-8.
2. **Phase 2 started while 14.2 and 14.6 were open**, contradicting §14's own gate. Either record
   those decisions or state that the gate post-dates phase 2.

**Majors**

- 14.9 (Code Mode deferred) contradicts §13 items 5-6, §10.1 and phase 8, so the active deliverable
  can never satisfy acceptance.
- `tool_search` is wired into the wrong object: `Deps` is built in `Orchestrator.__init__`
  (`turn/handler.py:118`), not `build_container`; tests construct `Orchestrator` directly.
- Code Mode's `channel="mcp_code_mode"` is never stated as a call-site requirement, and there is no
  test that reads the audit row.
- `tool_not_published` must produce `MCPError` on the native path and a rejected envelope on the
  meta-tool path; the plan does not say how the gateway distinguishes them.
- Required fixtures do not exist: no 30-tool/3-domain stdio fixture, and no tenant has 11+ reads
  (the largest allowed set is 10, so `_shortlist`'s `>SHORTLIST_OVER` branch is never exercised).
- The phase-2 test tables name tests that do not exist, and old-row derivation is tested only
  through `for_publication`, not through `publication_view`/`published_tools`.
- The backfill CLI sits in phase 8 but §9.1 tells the operator to run it before phases 4-5; §9.3
  promises a "forced recompute" the function does not have.
- "Behaves exactly as `c1fb4d5`" has no golden baseline, and the stdio test already asserts the new
  meta keys.
- Phase 7's `FindTools`/`FocusDomain` integration is underspecified: `_tools(ctx)`, the listing
  source, the `AgentView.domains` type, and the two exit-condition tests.
- **`invoke_published` loads the artifact unguarded when `domain` is set**, so a missing artifact
  raises instead of returning `tool_not_published` or a fallback label — the opposite of §4.1's
  "a read path must never raise because a label is unavailable". Fixed in the implementation:
  the load is wrapped and a test covers a missing artifact with `domain` set.
- Rollback with the column present is asserted in prose but not tested; a backfill write is
  indistinguishable from a normal publication, so "rollback of the backfill" is not possible.

**Nits:** the §15.1 mixed-source example again says `areas` where the code and tests say `tags`;
`ToolSpec(name=..., capability=...)` in §8.5 does not validate without `operation_kind`; the
`served()`/`call()` anchors; `fake_tools_mcp.py` needs no handler change for domain metadata; and
`test_mcp_stdio.py`'s module-local `desk`/`session`/`free_port` helpers must move to
`tests/helpers/` before a second stdio test file can reuse them.

**Disposition:** no document edit from this task. The one code defect — the unguarded artifact load
in `invoke_published` — was fixed and tested. The missing old-row read-path test was added, because
it covers the behavior phase 2 claims. Everything else is a planning-document correction queued for
the next planning pass.

---

## 13. Planning pass (2026-12-01)

The planning-document corrections queued by §8-§12 are applied. What changed:

| Finding | Resolution |
|---|---|
| Stale "no code has been changed" status lines | Both documents now carry a built-state line; the plan has a phase table with evidence (`3a769be`, `3fe870a`, `fb8959c`). |
| §14.9 vs §13/§10.1/phase 8 contradiction | §13 splits active (2, 3, 6, 7, 8) from deferred (4, 5); §10.1 marks 4/5 deferred; phase 8's `--domain` example is conditional. |
| 14.2 and 14.6 unrecorded | Both are `DECIDED 2026-12-01` as implemented by phase 2; §14's status line and concepts §9 updated. |
| `domain_source` mixed-source example | §15.1 and §4.1 step 7 now say `tags` as soon as any step falls back; concepts §6.2 repeated. |
| `publishing.py:293` reference | Removed; the text names the `read_only_hint`/`annotations` expression instead. |
| Phase-2 test names | §8.1/§8.2 list the tests that exist (old-row read path, missing artifact, Arabic label, selected areas, pairing, `matches`, corrupt artifact, event payload). |
| Backfill CLI ordering | §4.3 and §9.1 mark the CLI as phase 8 and conditional on phase 4; phase 2 ships the function only. |
| Missing 30-tool / 11-read fixtures | §8.4 gives the fixture recipe and states the expected counts explicitly. |
| `Orchestrator`/`Deps` wiring | §5.7 says `Orchestrator.__init__(tool_search=...)` feeds the `Deps` built in `turn/handler.py`, and `build_container` passes the setting. |
| `mcp_code_mode` call site | §4.4 says `invoke_tool` calls `invoke_published(..., channel="mcp_code_mode")`; native calls keep `mcp_stdio`. |
| Native vs meta `tool_not_published` shapes | §4.4 and §6.4/§13 state the native call is an `MCPError` and a meta-tool returns a rejected envelope. |
| Prompt byte-identity | §5.6 adds `tool_search`/`domains`/per-entry `domain` only when the flag is on, with a byte-identity test. |

