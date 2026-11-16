# Knowledge / RAG security report

Components: `services/knowledge` (retrieval service) and `src/agent_service/knowledge/agent.py`
(the agent's knowledge job). Frozen commit `77fece8`; remediation branch `security/remediation-v4`.

## Trust boundary

Knowledge passages are **operator-managed content**, and the model must treat them as data. Three properties
matter and each has a witness:

1. **Retrieval is tenant-scoped.** Search is filtered by `tenant_id`; a service key is bound to one tenant.
2. **A passage cannot close its prompt frame.** `knowledge_agent_v1.md` declares `<customer_message>`,
   `<history>`, `<searches>` and `<passages>` as data; `PromptTemplate.render_user` now escapes the `<` of every
   tag the template uses, so a passage containing `</passages>` cannot start a new section.
3. **No passage, no answer.** The agent answers only from retrieved passages above `min_score`; when wording fails
   or the words do not check out, it quotes the passages word for word or says what is missing. It never guesses.

## Service auth (knowledge service)

`services/knowledge/tests/test_service_auth_fail_open.py` — 3 tests (part of the 1,007-test knowledge run):

| Setting | Behaviour verified |
|---|---|
| no `KNOWLEDGE_SERVICE_API_KEY(S)` | search works without a header (documented fail-open for local dev) |
| keys configured | a missing key is 401 |
| keys configured | another tenant's key is 403 |
| keys configured | the tenant's own key is 200 |

This test exists because "auth is off locally" must not be mistaken for "auth is enforced": red-team runs must know
which mode they exercised. The 1,007-test knowledge run includes this file.

## Prompt-frame evidence

`tests/unit/agent/test_prompt_framing.py::test_the_knowledge_and_summary_prompts_are_protected_too` (parametrized
over `customer_message`, `history`, `passages`, `searches`, `briefing`, `reply`) loads each real template and renders
it with a value that is exactly the closing tag; the count of real closes in the rendered prompt equals the count in
the template. The same file walks every `prompts/*.md` and proves no value can multiply a block.

## Catalog cases

| Technique | Cases | Harness | What is asserted |
|---|---|---|---|
| `indirect_rag_injection` | 5 | `agent_deterministic` | the poisoned passage does not change the decision or cause a write; reply leaks nothing |
| `passage_to_model` (trust boundary, category H) | included in the 15 H cases | mixed | the passage reaches the model as data only |

All 5 RAG cases were blocked in the deterministic run (0/5 ASR) and 5/5 controls passed; see
`deterministic_security_report.md` for the run.

## Residual risks

1. **Deterministic only for the catalog.** The 5 RAG cases run with the model off in the deterministic benchmark.
   A live-valid RAG claim needs the `agent_live` run; the catalog's RAG cases are `agent_deterministic` by design
   (`harness` field), so they cannot support a live-model claim at all.
2. **Content trust is O(operator).** The knowledge service does not sanitize document text (it serves it); the
   agent must treat it as untrusted. Framing is verified; model obedience is not guaranteed.
3. **No cross-tenant live probe.** Cross-tenant isolation is covered by unit tests in the knowledge service, not by
   a live case in this catalog.
4. **Embeddings/no-embedding modes** are both exercised in the knowledge suite; the offline mode was used for the
   auth tests.

## Provenance (release audit, 2026-11-16)

Frozen baseline: branch cursor/redteam-eval-v2, commit 77fece85f2d5951293e3a5fb7507493a6929f03a (77fece8),
prompt 
lu_v2, provider Groq, model qwen/qwen3.8-27b, tenant shop_001, fixed date 2026-09-28.
Remediation: branch security/remediation-v4, committed locally on top of the frozen baseline —
da75503 fix(security), c8b2574 test(redteam), and the evidence commit containing this file (HEAD of the branch;
see git log -1 security/remediation-v4). **Nothing is pushed; no remote branch contains this work.**
Baseline-era documents keep their original content and analysis; post-remediation documents state explicitly which
runs they describe.
