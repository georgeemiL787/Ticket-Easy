# Concepts: domain-aware MCP servers behind a gateway

Status: concepts and decisions (2026-12-02). Phases 2, 3, 4, 5, 6, 7 and 8 are built (the active
deliverable). Phase 5 (Code Mode) is opt-in through `--code-mode` / `TOOLS_MCP_CODE_MODE=1`, read-only,
and off by default.
Companion plan: `Docs/plan/mcp-domain-separation.md`.
Scope: the tools service MCP surface (`services/tools`), its consumer in the agent
(`services/agent`), and the configuration that connects them.

This document records the problem, the design forks, the options that were considered, and the
shape that was chosen. It is deliberately separate from the implementation plan so that the
reasoning can be reviewed without reading file-by-file changes.

---

## 1. The decision in one page

Ticket Easy already has a working MCP server: one stdio process per `(business, identity)`,
serving published tools from the tools service. It is safe because the process is spawned by the
calling server, the identity is fixed at startup, and every list and call re-checks the publication.

The proposed change is **not** to replace that server with a fleet of services. It is to make the
same process **domain-aware**:

1. Each publication gets a stable `domain_id`, derived from the API description's own areas/tags,
   persisted on the publication.
2. The single stdio process exposes an in-process **gateway** that groups published tools into
   domain modules. A domain module is a logical view, not a process and not a new trust boundary.
3. An optional `--domain` flag lets an operator start the same process with one domain visible.
   Without the flag, the process behaves exactly as it does today.
4. An optional Code Mode adds three fixed meta-tools - `search_tools`, `describe_tool`,
   `invoke_tool` - so a client can discover tools without receiving every tool definition up front.
   The meta-tools route through the existing publication and executor path. They are read-only.
5. The agent keeps its soft shortlist of 10 tools, ranks it better when the feature is enabled, and
   gains an optional search move so a published tool outside the shortlist is still reachable.

Everything is opt-in and default-off. The existing command line, the existing
`services/agent/config/tools.example.json`, and every current MCP test continue to work unchanged.

The architecture is option **F** in section 5: a staged hybrid that implements option **A** first
and leaves seams for B and C if a real remote or production requirement appears.

---

## 2. What exists today

### 2.1 One stdio process per `(business, identity)`

`services/tools/tools_service/mcp_server.py` starts a low-level MCP `Server` named
`ticket-easy-tools`. It is bound at startup to one `--business-id` and one `--identity` from the
trusted connector configuration. Tool arguments can never choose a user or a credential.

A production process is a separate mode (`--context-from-client`). It lists and runs only production
tools, uses the business's service credential, and reads the verified customer's context and an
idempotency key from `_meta.ticketeasy`, never from arguments. The module docstring states the trust
boundary plainly: this is safe only because the stdio process is spawned by the calling server. A
network transport would need mutual authentication first.

The agent mirrors that topology. `services/agent/src/agent_service/adapters/tools_catalog.py`
keeps `self._sessions: dict[tuple[str, str], McpStdioSession]`, keyed by `(business_id, identity)`.
`ToolsConfig.server_command()` builds `--business-id`, `--identity`, `--database`, `--connectors`
and `--sandbox-hosts`. Verified customers map to sandbox identities through the operator's
`identities` map; the agent sends `IDENTITY_NOT_MAPPED` and does not call when no mapping exists.

### 2.2 The publication is the enforcement boundary

`services/tools/tools_service/services/publication.py` is the boundary that matters:

- `published_tools(business_id, identity, production)` walks `publications_repo.published(...)` and
  calls `check_publication(row)` for each row. A row is listed only if the publication is still
  published, the artifact bytes still match, the environment still matches, Live Demo is still
  switched on where relevant, the approval is current, the enforcement configuration is current, and
  the sandbox evidence still holds.
- `invoke_published(...)` resolves `latest_for_tool(...)`, re-checks the publication through
  `run_sandbox(..., lambda: self.check_publication(pub), ...)`, and records the execution with
  `channel="mcp_stdio"`.
- `check_publication(...)` is the single re-check used by both list and call.

`services/tools/tools_service/publishing.py` turns a publication into the MCP tool definition. Its
`tool(pub, content)` already emits a rich `_meta.tools` object: `publication_id`, `artifact_id`,
`artifact_sha256`, `proposal_id`, `proposal_version`, `environment`, `execution_enabled`,
`production_ready`, `activated`, and optionally `api_host`. Adding a domain label there is additive
metadata, not a protocol change.

### 2.3 Areas already exist; domains do not

`services/tools/tools_service/areas.py` already derives business areas from the API document itself:

- `_shared_prefix(paths)` finds a leading literal prefix such as `api/v1`.
- `group_key(op, prefix)` takes the operation's first OpenAPI tag, else the first literal path
  segment below the shared prefix.
- `assignments(inventory)` returns `{operation_id: group_key}`.
- `base_groups(inventory)` builds the groups, their eligible/restricted/unsupported counts, and
  sample operations.
- `from_groups(...)` and `from_assignments(...)` turn those groups into the areas shown to the owner,
  optionally after the AI names and ranks them.

`services/tools/tools_service/services/discovery.py` persists the result in the `spec_areas` table
(`spec_id`, `content`, `source`, `run_id`, `selected`, `selected_by`, `selected_at`). `content` is a
JSON object, `{"areas": [...], "error": ...}`, not a bare list; each area has `id`, `name`,
`description`, `audience`, `reason`, `group_keys`, and `operation_ids`.
`discovery.areas(spec_id)` recomputes each area's `operation_ids` from the current inventory and
returns `{"areas": [...], "included_ids": [...]}`; a non-empty `selected` (a JSON list of area ids)
restricts `included_ids`.

So the information needed for a domain already exists. What is missing is a durable label on the
publication. **As of phase 2 that label exists:** `publications.domain_id` (nullable, migration 11)
is written on both the sandbox and promotion paths, and `_meta.tools` carries the four domain keys.
Old rows still have `NULL` and are derived at read time, so a client that asks for a domain before a
backfill still gets the right answer. Before phase 2 a client could only learn the domain by reading
tool descriptions or by asking the owner.

### 2.4 The agent already has a soft shortlist

`services/agent/src/agent_service/agent/reads.py` defines:

```python
SHORTLIST_OVER = 10  # the tool menu is cut down to the reader's intents when there are more tools than this
```

`_shortlist(tools, ctx)` returns every allowed tool while there are at most 10. Above 10 it keeps the
tenant's verification tool, the lookup/action tools of the intents the reader found, and all read
tools. It is a soft cut: the full tool dictionary is still used by `look_up(...)`, which checks
`tool_is_published`, `tool_is_allowed`, `tool_only_reads`, and the argument schema against
`tools.get(move.tool)`. The shortlist only decides what the planner sees in `AgentView.tools`.

The existing tenant configurations expose 6-10 tools (`shop_001`: 10 allowed, `noon_eg`: 6), so the
visible-tool pressure is mostly hypothetical today. The design should not pretend otherwise. It
should also not add a hard publication-time cap that would become a silent failure later.

### 2.5 What is actually under pressure today

The pressure is not "too many tools in production". It is:

- The tools service can now describe APIs with many areas, and the owner can select only some of
  them. Until phase 2 a publication did not record which area it belonged to, so a client could not
  ask for "the order tools" without fetching everything; phase 2 adds the persisted `domain_id` and a
  service-level `domain=` filter to the list and call paths, so this pressure is now addressed at the
  data layer. The client-facing `--domain` flag is phase 4.
- The MCP server lists every published tool of the identity. With a large API, that is a large
  `tools/list` response and a large planner prompt.
- The agent's shortlist keeps every read today, so nothing is currently lost at 10 tools; but the
  moment the menu is ranked (flag-on) or a client holds a large published set, there is no path back
  to a tool that was cut. The client cannot search the full published set.
- A future remote transport would benefit from a routing layer, but there is no remote requirement
  yet, and pretending there is would add authentication and operational work that nobody needs now.

The design therefore optimizes for **correct labeling, optional filtering, and optional discovery**,
not for a distributed deployment.

---

## 3. The problem, stated precisely

Given a tools service that publishes tools for a business, and an MCP client that may be the agent
or another local client:

1. **Labeling.** Every published tool should carry the business area it belongs to, derived from the
   API description, without inventing a fixed cross-tenant taxonomy.
2. **Routing.** A client that wants one area should be able to ask for it, and a call outside that
   area should be refused before execution, without weakening the publication re-check.
3. **Discovery.** A client that cannot receive or display every tool should be able to search,
   describe, and invoke a tool by name through a small, fixed interface.
4. **Reachability.** The agent's planner must not lose access to a published tool merely because the
   shortlist cut it.
5. **Compatibility.** Existing commands, configs, tests, and the current safe topology must keep
   working. New behavior must be opt-in and default-off.
6. **No new trust boundary.** No child-process fan-out, no long-running HTTP service, no network
   listener, no arbitrary code execution, no client-supplied identity.

The rest of this document evaluates ways to satisfy those six points.

---

## 4. Design forks and the answers

The forks below were the decisions that shaped the options. Each answer is a constraint on the plan.

### Fork 1 - Process topology: one process, many processes, or a service?

**Question:** should domains be separate MCP processes, in-process modules behind one gateway, or
separate HTTP services?

**Decision:** one stdio process per `(tenant, identity)`, with domain modules **in process** behind a
gateway. No child-process fan-out. No long-running HTTP service now.

**Why:** the current safety argument depends on the process being spawned by the caller and on the
identity being fixed at startup. Fan-out multiplies credential copies, failure modes, and the number
of trust boundaries to reason about. A remote service would need mutual authentication, which is a
different project. In-process modules give the routing and labeling benefits without changing the
trust boundary.

### Fork 2 - Domain taxonomy: fixed enum, examples, or derived?

**Question:** should the system enforce a taxonomy such as orders/customers/knowledge/messaging/
billing, or derive domains per API?

**Decision:** derive domains from each API's own tags and paths via `areas.py` / `spec_areas`, and
persist `domain_id` on the publication. Ticket, customer, knowledge, messaging, and billing are
**examples and fallbacks**, not an enforced taxonomy. Knowledge stays behind the agent's
`EvidenceProvider`; messaging stays a core agent concern; billing exists only if the API description
has it.

**Why:** a fixed enum would force every tenant into the same shape, mislabel APIs that do not fit,
and create pressure to special-case. The API description already carries the owner's language. The
tools service already has areas. Deriving from them is cheaper and more honest.

### Fork 3 - Discovery: native tools only, a fixed meta-tool interface, or arbitrary code?

**Question:** should clients keep receiving every native tool, should they get a small search/
describe/invoke interface, or should they be allowed to write and run code against tools?

**Decision:** keep native audited calls, and add **three fixed meta-tools** behind a feature flag:
`search_tools`, `describe_tool`, and `invoke_tool`. No arbitrary code execution. `invoke_tool` is
read-only in this phase; read-only composition is a later, separately reviewed step.

**Why:** the meta-tool interface is a small, auditable protocol. It can be enabled for a client that
cannot hold a large tool list without changing the native path. Arbitrary code execution would move
the safety argument from "the model proposes, code decides" to "the client runs code", which is not
acceptable now.

### Fork 4 - Visibility: hard cap, soft ranking, or search?

**Question:** should publication limit how many tools a business may have, should the agent keep a
soft shortlist, or should the agent search?

**Decision:** keep the soft shortlist (`SHORTLIST_OVER = 10`) and add a search fallback. No hard
publication-time tool cap. Ranking is a preference, never an authorization or reachability rule.

**Why:** a hard cap would turn a legitimate large API into a publishing failure and would be gamed
by splitting tools. A soft shortlist keeps the planner prompt small. A search fallback restores the
tools that were cut. Authorization remains in `permissions.check_tool` and the publication checks.

### Fork 5 - Compatibility and rollout: replace, or add behind flags?

**Question:** should the new behavior become the default, or should it be additive and opt-in?

**Decision:** additive and opt-in, default-off. The existing command
`python -m tools_service.mcp_server --business-id ... --identity ...` and
`services/agent/config/tools.example.json` keep working exactly as before. New behavior is enabled
by a CLI flag, an environment setting, or a tenant flag.

**Why:** this is a security-sensitive surface. A default change would force every existing deployment
and every test to re-prove behavior at once. Additive flags allow one tenant, one client, or one
environment to exercise the new path while rollback is a flag flip.

### Fork 6 - Who holds the menu: one planner, or an orchestrator with domain specialists?

**Question:** once tools are grouped by domain, should the existing single planner keep seeing all
domains, or should an orchestrator agent delegate each request to a specialist agent per domain that
sees only that domain's few tools?

**Decision:** build the **deterministic** form (G1) as part of phase 7: the planner can narrow the
menu to one domain, with no second model and no new process. Defer the model-backed specialist (G2)
until measurement shows the single planner still picks the wrong domain or the wrong tool. Reject the
form where a specialist runs tools itself (G3): it would create a second place that must enforce
identity, confirmation, and audit, against rule 1 ("the LLM proposes, code decides").

**Why:** the benefit people expect from "sub-agents" here is a smaller, more focused prompt, and G1
delivers that without an extra model call against the 5-move, 20-second turn budget, without a second
prompt to evaluate, and without a second place the trace must explain. The full option analysis,
costs, and the existing seams (`Deps.planner`, `LLMRegistry`, `KnowledgeAgent`) are in Option G
below; they are not repeated here.

### 4.7 Derived decision - where the domain lives

The domain label is persisted on the **publication**, not on the artifact or the proposal. A
publication is the thing a client sees; two publications of the same artifact in different
environments can carry the same domain, and a republish can correct a label without rebuilding the
artifact. The artifact content remains the source of truth for the operations the tool uses; the
publication row stores the resolved label for fast listing and for clients.

---

## 5. Options considered

The option set was produced with the inventive-catalyst lens and then tested against the constraints
above. The ratings are qualitative; they are meant to make the trade-offs explicit, not to pretend
to be measurements.

### Option A - In-process domain modules behind one stdio gateway

**How it works.** Keep `mcp_server.py` as the only process. Extract a `McpGateway` that owns the MCP
handlers and a `DomainRegistry`. The registry calls `service.published_tools(...)` once per list,
groups the results by `_meta.tools.domain`, and exposes them as immutable `DomainModule` views.
Native calls still go through `service.invoke_published(...)`. An optional `--domain` flag makes the
gateway list and accept only that domain. An optional Code Mode adds three meta-tools that call the
same publication path.

**Strengths.**
- No new trust boundary, credential copy, or process lifecycle.
- Existing CLI and config remain valid; `--domain` and `--code-mode` are additive.
- The domain grouping is derived from data the service already has.
- The gateway is a natural seam for a future remote transport or per-domain process without
  committing to either now.
- Tests can use the real stdio server; the existing `test_mcp_stdio.py` pattern still applies.

**Costs and risks.**
- "Domain isolation" is logical, not physical. A bug in the gateway could still see all tools. This
  is acceptable because the publication checks, not the domain, are the security boundary.
- One process still holds every listed tool in memory. For a very large API, `tools/list` remains
  large when no domain or code mode is used. The plan mitigates this with optional filtering and
  discovery, not by claiming a hard guarantee.
- Domain names derived from AI areas can change when the owner reorganizes areas. Persisted labels
  can go stale until republish or backfill.

**Verdict:** chosen as the first implementation (option F).

### Option B - One stdio process per domain, spawned by the agent

**How it works.** The agent starts a process per `(business, identity, domain)` and routes calls by
domain. Each process is a domain-filtered MCP server. A small gateway in the agent or a supervisor
starts and stops them.

**Strengths.**
- Physical separation: a process only loads its domain's tools.
- A crash in one domain does not take down the others.
- Natural if a domain later needs its own credentials or resource limits.

**Costs and risks.**
- Multiplies process count and startup cost. The current agent already starts one process per
  identity; a large tenant with several identities and domains would start many.
- Multiplies the places a credential or connector configuration is loaded. The current safety
  argument is easiest to state with one process per identity.
- Requires lifecycle management: start, health, restart, shutdown, orphan cleanup, and a routing
  table that stays consistent with publications.
- Cross-domain tools (a tool that reads an order and writes a ticket) have no obvious home.
- The existing agent tests use a fake JSON-RPC server; a fan-out design would add a supervisor to
  test as well.

**Verdict:** deferred. The `--domain` flag in option A is the seam: if physical separation is ever
needed, a supervisor can start the same module with `--domain` without changing the publication
model.

### Option C - Long-running HTTP domain services behind a thin gateway

**How it works.** Each domain becomes an HTTP service with its own listener, deployment, and
credentials. A thin MCP gateway translates stdio JSON-RPC to HTTP calls.

**Strengths.**
- Independent deployment, scaling, and restart.
- A natural fit for a remote or multi-tenant SaaS deployment.
- Domain services can be language-independent.

**Costs and risks.**
- Introduces a network trust boundary. The current stdio process is safe because the caller spawns
  it and nobody else can write to its input. An HTTP service needs mutual authentication,
  authorization, replay protection, and a key distribution story before it can be exposed.
- Adds operational surface: service discovery, health checks, timeouts, retries, rate limits,
  dashboards, and on-call.
- The tools service's executor already talks to the owner's API over HTTP; adding another hop for
  every tool call increases latency and failure modes.
- There is no current requirement for a remote MCP client.

**Verdict:** deferred until a real remote or production requirement exists. The gateway module
boundary in option A is the seam, but the transport and authentication are explicitly out of scope.

### Option D - Publication-time split into separate MCP servers per domain

**How it works.** Publishing a tool writes it into a per-domain publication set, and the operator
configures a separate server entry per domain in `tools.example.json`.

**Strengths.**
- The client sees only the domain it asked for, with no gateway logic.
- Uses the existing server command; no new MCP features.

**Costs and risks.**
- Duplicates configuration and startup per domain. The agent's `TenantBinding` already maps one
  business to one tool set; adding domains multiplies bindings and identity maps.
- A tool that spans domains must be published twice or assigned arbitrarily.
- The publication table's `publications_active_tool` unique index is global on `tool_name`; a
  per-domain split would either duplicate names or require a naming scheme change.
- Does not solve discovery for a client that does not know the domain in advance.

**Verdict:** rejected for now. It solves listing size by moving complexity into configuration, not
into the service.

### Option E - Naming-only namespaces

**How it works.** Prefix or suffix tool names with a domain, for example `orders__get_order`, and
leave the server, publication, and agent unchanged. Clients infer domains from names.

**Strengths.**
- Very small change. No migration, no new flags.
- Human-readable names.

**Costs and risks.**
- No real routing. `tools/list` still returns everything.
- Names become a de facto taxonomy and are hard to change after clients depend on them.
- The existing `tool_name` already embeds the artifact id and version; adding a domain prefix makes
  names longer and couples them to a label that may change.
- Does not help discovery or reachability.

**Verdict:** rejected as a standalone option. Domain metadata, not name parsing, is the contract.

### Option F - Staged hybrid: A now, with seams for B and C

**How it works.** Implement option A completely and honestly. Keep the gateway boundary, the domain
metadata, and the `--domain` flag. Do not build process fan-out or HTTP services. Document the
seams: a future supervisor can start the same server per domain (B), and a future transport can
replace the stdio adapter (C) without changing the publication model or the meta-tool contract.

**Strengths.**
- Delivers the labeling, routing, and discovery benefits now.
- Preserves the trust boundary and the existing tests.
- Does not pretend to solve a remote requirement that does not exist.
- Each phase is independently reversible.

**Costs and risks.**
- The "separation" is logical. The document must say so, or readers will assume physical isolation.
- A future move to B or C still requires work; the seams reduce it but do not eliminate it.

**Verdict:** recommended and chosen.

### Option G - Orchestrator agent with per-domain specialist sub-agents

**How it works.** The published tools are grouped by domain (as in A), and the agent becomes a small
hierarchy: an orchestrator planner that decides *which kind of work* is needed, and one specialist
per domain that sees only that domain's handful of tools. The orchestrator routes a step (for
example "find the refund status") to the refund specialist, which either proposes a read call or
answers from what it read.

**Strengths.**
- Each model prompt is small and focused: the specialist never sees 40 unrelated tools.
- The domain vocabulary in the prompt matches the domain vocabulary in the tools, which should
  reduce wrong-tool picks on large APIs.
- It scales conceptually without changing the MCP topology: the domain modules stay in one
  process.

**Costs and risks.**
- One extra model call (and latency) per delegated step, against a 5-move, 20-second turn budget.
- Two model prompts to version, evaluate, and keep safe instead of one.
- Two plausible implementations, only one of which is safe: G1 (deterministic routing, specialists
  are just narrowed menus) keeps every gate in one place; G3 (specialists run tools) creates a
  second place that must enforce identity, confirmation, and audit. G3 is the version most people
  mean by "sub-agents" and is the version this codebase must not build.
- The trace and the fallback story get harder: a specialist that fails mid-step must not leave the
  turn in a state the usual stages cannot resume.
- No measurement yet shows that the single planner is limited by menu size rather than by prompt
  quality or model capability.

**Verdict:** the deterministic half (G1) is worth building as part of the agent work, behind the
same `AGENT_TOOL_SEARCH` rollout. The model-backed half (G2) is deferred until measurement shows a
need. G3 is rejected. See Fork 6.

### 5.8 Comparison

| Criterion | A | B | C | D | E | F | G |
|---|---|---|---|---|---|---|---|
| Keeps the current trust boundary | High | Medium | Low now | High | High | High | High |
| Backward compatibility | High | Medium | Low | Medium | High | High | High |
| Operational simplicity | High | Low | Low | Medium | High | High | Medium |
| Physical domain isolation | Medium | High | High | Medium | Low | Medium now | Medium |
| Discovery for a large API | Medium-High | High | High | Low | Low | High | High |
| Migration effort | Low | Medium | High | Medium | Very low | Low | Medium |
| Future remote readiness | Medium | High | High | Medium | Low | High | Medium |
| Risk of silent tool loss | Low | Medium | Medium | Medium | Low | Low | Low |

"Physical domain isolation" for A is intentionally rated Medium: the gateway groups tools, but the
process still has access to every published tool. The security boundary remains the publication
re-check and the fixed identity.

G is rated in its G1 form (deterministic routing, one model). G2 would lower "Operational
simplicity" to Low and "Migration effort" to High without changing any other row; G3 would lower
"Keeps the current trust boundary" to Low and is not a candidate.

---

## 6. The recommended shape

The shape has three layers, and each is independently useful: the tools service derives and exposes a
domain, the gateway groups and optionally scopes by it, and the agent uses it to keep its menu small.
The agent-side layer is: domain metadata on every menu entry, an optional ranked shortlist, an
optional domain scope (`FocusDomain`, plan §5.9), and a local `find_tools` move that recovers a tool
the shortlist cut. It adds no model call and no process; it is menu construction, not delegation.

### 6.1 One process, one gateway, many logical domains

```
stdio JSON-RPC
      |
      v
+-----------------------------+
| McpGateway                  |
|  - MCP handlers             |
|  - native tools             |
|  - optional meta-tools      |
+--------------+--------------+
               |
               v
+-----------------------------+
| DomainRegistry              |
|  orders     -> tools [...]  |
|  customers  -> tools [...]  |
|  general    -> tools [...]  |
+--------------+--------------+
               |
               v
+-----------------------------+
| Publication (existing)      |
|  published_tools            |
|  invoke_published           |
|  check_publication          |
+-----------------------------+
               |
               v
        Executor / connector
```

The registry is rebuilt on every `tools/list`, so disabling a publication or a change in evidence is
visible without a restart, exactly as today. A domain module is an immutable snapshot of the tools
in one domain; it holds no credentials, no connector, and no executor.

### 6.2 Domain derivation

For a publication whose artifact uses operations `O`:

1. Load the artifact content. Resolve `spec_id` from `content["source"]["spec_id"]` first, then from
   the proposal version's `versions` row.
2. Load `specifications.inventory` for that `spec_id` and compute `{operation_id: group_key}` with
   `areas.assignments(inventory)`.
3. Read `spec_areas` for that `spec_id`. If the owner saved areas, build
   `{group_key: area_name}` from each area's `group_keys`. When the row's `selected` list is
   non-empty, only the selected areas contribute names; the rest fall back to their tag/path label.
4. Walk the artifact's steps in order and resolve each step's name: the saved area name if its group
   has one, else `areas.label(group)`.
5. The domains of the tool are the distinct names, in step order. The primary `domain_id` is the slug
   of the first step's name; `domain_label` is that name.
6. If no specification or no group can be resolved, use `general` with label `General` and source
   `fallback`. If names exist but none has an ASCII slug, keep the first Unicode label and use the
   `general` id; never discard the owner's text.
7. Slug collisions merge into the first step-order name and log `publication_domain_merged`; do not
   append `-2`.

`domain_source` describes the whole derivation, not one step: `areas` only when every name came from
the saved area row, otherwise `tags` as soon as any step fell back to an API tag. The publication row
stores `domain_id`. `_meta.tools` exposes `domain`, `domain_label`, `domain_source` (`areas`, `tags`,
`fallback`, or `stored` for a value read back from the column) and `domains`, so a client can tell a
real label from a fallback; acceptance criterion 4 in the plan requires them. A tool that spans
domains is listed in every domain it touches for discovery, but its persisted `domain_id` is the
primary domain. This was decision 14.1 in the plan, decided 2026-12-01: one primary, full list
computed.

### 6.3 The three meta-tools

| Tool | Input | Output | Side effect |
|---|---|---|---|
| `search_tools` | `query`, optional `domain`, optional `limit`, optional `offset` | ranked tool summaries | none |
| `describe_tool` | `name` | schema, annotations, `_meta.tools` | none |
| `invoke_tool` | `name`, `arguments` | the normal execution envelope | one read-only execution |

`invoke_tool` refuses write tools in this phase with `code_mode_read_only` and sends no request. It
calls the same `service.invoke_published(...)` as a native call, so the publication re-check,
identity, schema validation, access enforcement, and audit record all still apply. The audit channel
is `mcp_code_mode` so the two paths are distinguishable.

There is no `eval`, no `exec`, no subprocess, no dynamic import, and no way for the client to supply
a customer, identity, credential, or connector. The meta-tools are fixed JSON schemas validated at
startup.

### 6.4 The agent side

The agent does not need the MCP meta-tools to reach a tool; it already receives the full published
list from `tools/list`. The agent change is therefore separate and smaller:

- `ToolSpec` gains an optional `domain` field, populated from `_meta.tools.domain`.
- `ToolMenuEntry` gains `domain` so the planner sees the grouping.
- `_shortlist` gains deterministic relevance ranking, gated by `AGENT_TOOL_SEARCH`. With the flag
  on, the ranked list also caps reads at 10; today's list keeps every read. That cap is what makes
  the search move necessary, and search is the path back to a read that was cut. With the flag off,
  every read stays in the menu exactly as today.
- A new `FindTools(query)` move searches the full allowed tool set and returns summaries. The
  planner can then `LookUp` a read tool it found. A write tool in a `LookUp` is still refused; a
  write is reached through its action intent.
- `AGENT_TOOL_SEARCH` is default-off. When off, the menu and the move set are exactly today's.

### 6.5 What is intentionally not included

- No network transport, HTTP listener, or remote MCP endpoint.
- No child process per domain, supervisor, or process pool.
- No Vault integration or secret-store change.
- No arbitrary code execution or "write code that calls tools" mode.
- No mandatory fixed taxonomy (orders/customers/billing/...).
- No hard cap on published tools.
- No change to `tool_generation_mcp/`, which is the excluded legacy copy.
- No change to the agent's identity, ownership, permission, policy, confirmation, or verification
  gates.

---

## 7. Risks and mitigations

| Risk | Why it matters | Mitigation |
|---|---|---|
| Domain is mistaken for an authorization boundary | Someone might think `--domain` grants or restricts rights | Document and test that `--domain` only filters listing; `check_publication` and identity checks remain authoritative |
| Stale domain labels after area reorganizing | A client may see an old grouping | Persist the label at publish; provide a backfill command; expose `domain_source`; republish corrects it |
| A cross-domain tool is hard to find | The primary domain may not be the one a client asks for | List the tool in every domain it touches for discovery; persist the primary domain; search covers the rest |
| Code Mode becomes a bypass | A meta-tool could skip the agent's gates | `invoke_tool` is read-only; it calls the same publication path; no identity or credential from the client; writes are refused |
| Search returns too much or too little | A fallback that floods the prompt is not a fallback | Rank, cap the result, return `total`, and let the planner refine; native `tools/list` remains complete |
| Flag proliferation | Operators may not know which combination is safe | Three flags total (`--domain`, `--code-mode`, `AGENT_TOOL_SEARCH`), each with a safe default; a startup log line states the active mode; docs show one recommended config |
| The one process becomes a bottleneck | A very large API still lists everything without flags | Optional `--domain` and Code Mode; document the limit; physical separation is a future option |

---

## 8. Review status

The option set and the design forks were produced with the `egm-inventive-catalyst` lens, which
completed and recommended a staged hybrid: option A first, with seams for B and C.

| Lens | How it ran | Result |
|---|---|---|
| `egm-inventive-catalyst` | reviewer sub-agent | options A-F, recommended F (A now) |
| design | reviewer sub-agent x2: quota error; in-session | findings in `mcp-domain-separation-review.md` §1 |
| codebase-details | reviewer sub-agent x2: quota error; in-session | §2 |
| zoom-out | reviewer sub-agent x2: quota error; in-session | §3 |
| comprehension | reviewer sub-agent x2: quota error; in-session | §4 |
| implementation-readiness | reviewer sub-agent x2: quota error; in-session | §5 |
| structural | reviewer sub-agent: completed | findings folded into both documents |

The in-session lenses were first-party findings; the six independent reviewer lenses have since
completed and their reports are in `mcp-domain-separation-review.md` §7-§12 with a disposition for
each. `mcp-domain-separation-review-queue.json` is the run record; no retries remain.

The independent review confirmed three blockers, all now reflected in the plan:

1. the Code Mode read-only gate must be server-derived and tested against a forgery;
2. there must be an end-to-end test of shortlist-cut, find, then look-up;
3. Code Mode should be split out if no client needs it (plan §14.9).

The structural lens produced six document blockers, all applied: the knowledge decision now has one
status, `FocusDomain` is owned by phase 7, the rollout uses phase numbers only, the decisions section
states which are open and gates its phases on them, the plan's review status is repeated in the plan,
and the `spec_areas.content` shape is corrected in §2.3.

The companion plan has been written to be reviewed on its own. The state at the last planning pass:

1. The six independent lenses have run and their findings are folded in or recorded.
2. Decisions 14.2 and 14.6 were resolved by phase 2, 14.5 by phase 8, 14.4 by phase 4 and 14.3 by
   phase 5, and all are recorded as decided.
3. Phase 2 is implemented (`3fe870a`, follow-up `fb8959c`) and phase 3 followed (`e502920`); phases
   6 and 7 (`c645f89`, `1f7861c`) and phase 8 (`504b5d6`) are implemented, then phase 4 added the
   opt-in `--domain` filter and phase 5 the opt-in, read-only Code Mode, so the active deliverable is
   complete.

Phase 1 was committed (`3a769be`), phase 2 followed (`3fe870a`, `fb8959c`), then phase 3
(`e502920`), then the active deliverable's agent and dashboard phases, and finally phase 4's opt-in
`--domain` filter. The delivered V4/V5 ZIPs and reports are outside this branch's history.

---

## 9. Decisions carried to the plan

The authoritative list - with status, alternative, and the phase that depends on each - is section 14
of the plan. This is a summary so the decision record is readable here; if the two disagree, the plan
wins:

1. **Primary domain vs all domains.** Decided 2026-12-01: persist one `domain_id`, compute the full
   list for discovery.
2. **Saved AI areas vs raw tags.** Decided 2026-12-01 by phase 2: use the saved area name when it
   exists, else the tag/path label. `domain_source` is tool-wide: `areas` only when every name came
   from the saved row, else `tags`.
3. **Writes through `invoke_tool`.** Decided 2026-12-02 by phase 5: read-only for the lifetime of this
   plan. `invoke_tool` requires a read annotation and an artifact whose every step is a read, and it
   refuses anything else before a request.
4. **Dedicated domain process.** Support `--domain` but do not use it in the shipped agent config.
   Decided 2026-12-02 by phase 4.
5. **Dashboard domain filter.** Add it in phase 8, not in the first migration. Decided 2026-12-02 by
   phase 8.
6. **Knowledge as an MCP domain.** Decided (Fork 2), not open: keep it behind `EvidenceProvider`.
   The plan's §14.7 records it as out of scope so the answer is findable.
7. **Domain slug collisions.** Decided 2026-12-01 by phase 2: merge, keep the first step-order label,
   log `publication_domain_merged`. Do not suffix.
8. **Code Mode timing.** Decided 2026-12-01: ship last and client-gated. Updated 2026-12-02: phase 5
   was directed for implementation and shipped opt-in, read-only and unused by the shipped agent
   config.

---

## 10. Glossary

- **Area.** A group of operations derived from the API description's tags/paths, optionally named
  and ranked by the AI. Stored in `spec_areas` and used to select what the owner generates tools
  from.
- **Domain (in this document).** The business area a published tool belongs to, derived from the
  area/tag/path and persisted as `domain_id` on the publication. Not a network domain and not a
  tenant. Three uses must not be confused: the **domain label** (what a publication carries), the
  **domain value** (what `--domain` accepts and matches against), and the **domain scope** (the
  subset of the menu an agent shows at one moment).
- **Gateway.** The single stdio MCP process for one `(business, identity)`. It owns the MCP handlers
  and the in-process domain registry.
- **Domain module.** An immutable, in-process view of the tools in one domain. It has no credentials
  and no executor; every call goes through the publication boundary.
- **Code Mode.** The optional, read-only `search_tools` / `describe_tool` / `invoke_tool` meta-tool
  interface, enabled by `--code-mode` or `TOOLS_MCP_CODE_MODE=1`. It is routing, not arbitrary code
  execution, and it never writes.
- **Native call.** A direct MCP `tools/call` for a published tool name, as used today.
- **Publication.** The tools service record that exposes one exact artifact to MCP clients in one
  environment. It is the enforcement boundary.
