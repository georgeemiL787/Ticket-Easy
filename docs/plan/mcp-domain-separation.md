# Plan: domain-aware MCP servers behind a gateway

Status: active deliverable complete and the optional flags shipped (2026-12-02). Phases 2, 3, 4,
5, 6, 7 and 8 are implemented. Phase 5 (Code Mode) is opt-in through `--code-mode` /
`TOOLS_MCP_CODE_MODE=1` and off by default. Read the whole file before starting a phase. Each later
phase starts only after this plan and `Docs/plan/mcp-domain-separation-concepts.md` are approved for
that phase.

Built state:

| Phase | State | Evidence |
|---|---|---|
| 0 Baseline | done | tools `753 passed, 1 failed`; agent `4270 passed, 1 failed`. Both failures pre-date this work (route-count drift; old group-name wording in a V5 report) and are recorded in §12. |
| 1 Concepts and plan | done | `3a769be` |
| 2 Derive and persist publication domains | done | `3fe870a`, follow-up `fb8959c`; tools `774 passed, 1 failed` (the same route-count drift) |
| 3 Gateway extraction | done | `e502920`; tools `781 passed, 1 failed` (the same route-count drift) |
| 4 `--domain` filter | done | `feat(tools): add an optional domain filter to the MCP gateway`; tools `789 passed, 1 failed` (the same route-count drift) |
| 5 Code Mode | done | `feat(tools): add opt-in read-only Code Mode meta-tools`; off by default; tools `837 passed, 1 failed` (the same route-count drift) |
| 6 Carry domains and rank the shortlist | done | `c645f89`; agent `4283 passed, 1 failed` (the same old group-name wording in a V5 report) |
| 7 Find-tools and domain scope | done | `1f7861c`; agent `4307 passed, 1 failed` (the same pre-existing wording failure in a V5 report) |
| 8 Backfill, dashboard badge, docs | done | `504b5d6`; tools `786 passed, 1 failed` (the same route-count drift) |

Review status (2026-12-01): all six independent review lenses completed. Their reports are in
`Docs/plan/mcp-domain-separation-review.md` §7-§12, each with a disposition. The open items that must
be closed before the phase they own are listed in that file; the ones folded into this document are
already applied below. `mcp-domain-separation-review-queue.json` is the run record and needs no
further retries.

Branch: `feat/mcp-domain-separation`, created from `security/remediation-v5` at `c1fb4d5`.
Do not touch `tool_generation_mcp/` (the excluded legacy copy). Do not delete or commit the
repository-root untracked `redteam_*.json` and `scan.json`, or `Docs/reports/george_weekly/`. Do not
modify, rebuild, or replace the delivered V4/V5 ZIPs or their reports (they are outside this branch's
history); the only planned edit under `Docs/reports/security_v5/` is the additive
authorization-matrix row in section 8.4.


## Contents

0. How to use this plan · 1. Goals, non-goals, invariants · 2. Target architecture ·
3. Data model and migration · 4. Tools service changes · 5. Agent changes · 6. Behavior contracts ·
7. Security and trust boundary · 8. Tests · 9. Migration and backfill · 10. Rollout and rollback ·
11. Observability · 12. Phases and commits · 13. Acceptance criteria · 14. Decisions that need an
answer · 15. Appendix: worked examples · 16. Phase evidence template

---

## 0. How to use this plan

Each implementation phase (2 to 8) is independently reviewable and reversible. Every such phase
ends with:

1. the targeted tests for that phase green;
2. the existing suites still green;
3. a small commit with the message proposed in section 12;
4. a short note in the phase's "evidence" block: commands run, counts, and any deviation.

If a phase reveals that an earlier decision is wrong, stop and update this document before
continuing. Do not accumulate half-applied behavior across phases.

The plan is intentionally written against the current code, not an imagined refactor. Today one
stdio process is spawned per `(business, identity)`; its identity comes from the trusted connector
config at startup, and every list and call re-checks the publication through `check_publication`. A
separate production mode reads the verified customer from `_meta.ticketeasy`. Areas already exist and
are derived from the API's tags/paths; publications gained a derived `domain_id` in phase 2. The
agent receives the published list, shows the planner a menu built by `_shortlist`, and `look_up`
re-checks publication, permission, read-only, schema and identity. Phases 2-8 add the domain label,
`--domain`, Code Mode and the agent search move without changing that boundary.

The main existing anchors are:

| Concern | Current file |
|---|---|
| MCP process and handlers | `services/tools/tools_service/mcp_server.py` |
| Publication list/call boundary | `services/tools/tools_service/services/publication.py` |
| MCP tool definition and metadata | `services/tools/tools_service/publishing.py` |
| Area derivation | `services/tools/tools_service/areas.py` |
| Area persistence and selection | `services/tools/tools_service/services/discovery.py` |
| Schema migrations | `services/tools/tools_service/persistence/migrations/versions.py` |
| Service facade | `services/tools/tools_service/service.py` |
| Promotion publication insert | `services/tools/tools_service/services/promotion.py` |
| Agent MCP client | `services/agent/src/agent_service/adapters/tools_catalog.py` |
| Agent shortlist and menu | `services/agent/src/agent_service/agent/reads.py` |
| Agent move models | `services/agent/src/agent_service/domain/agent.py` |
| Agent move checks and dispatch | `services/agent/src/agent_service/agent/loop.py` |
| Planner prompt | `services/agent/prompts/planner_v1.md` |
| Tool spec contract | `services/agent/src/agent_service/contracts/tools.py` |

Terms used with a specific meaning in this plan:

- **Tenant / business**: the same entity. The tools service field is `business_id`.
- **Publication**: a reviewed artifact released as an MCP tool. A publication is valid only while
  `check_publication` passes; it is the enforcement boundary, not just a record.
- **Publication view**: the API/dashboard dict for one publication
  (`Publication.publication_view`), distinct from the MCP tool definition built by `publishing.tool`.
  Both carry the four domain keys; the API uses `domain_label`.
- **Area**: the existing grouping derived from an API's tags/paths (`areas.py`, persisted in
  `spec_areas`). A domain is an area label attached to a publication; it is not a new grouping.
- **DomainInfo**: the frozen value object `domains.py` returns; `primary`, `label`, `all`, `source`.
  It is internal. Its `meta()` is not the wire object (see §4.1).
- **DomainModule**: the frozen, in-process view of one domain's published tool definitions, built by
  `DomainRegistry` (§4.4). It holds no credentials and cannot execute.
- **DomainRegistry**: per-process, per-request reader of `service.published_tools` that groups
  definitions into `DomainModule`s, optionally narrowed to `--domain`.
- **Wire meta**: the keys on `_meta.tools` in a tool definition: `domain`, `domain_label`,
  `domain_source`, `domains` (§6.3).
- **Code Mode**: the optional, read-only `search_tools` / `describe_tool` / `invoke_tool` meta-tools
  in §4.4. It is not arbitrary code execution; it is off by default and §14.9 records its opt-in
  shipment.
- **Intent**: a tenant-configured request type; its `kind` is lookup, action or knowledge, and an
  action intent names the tool that performs it. The reader is the understanding stage that maps a
  customer message to intents.
- **Move**: one proposed step the planner returns (`LookUp`, `SearchPolicy`, `ProposeAction`,
  `AskCustomer`, `HandOver`, `Reply`, and later `FindTools`/`FocusDomain`). Code checks and executes
  it; the model never runs a tool.
- **Shortlist**: the bounded tool menu `reads._shortlist` builds for the planner. Today it keeps
  every read and cuts writes outside active intents.

---

## 1. Goals, non-goals, invariants

### 1.1 Goals

1. Persist a stable `domain_id` on every new publication, derived from the API description's areas
   or tags/paths.
2. Group published tools into in-process domain modules behind the existing stdio MCP server.
3. Add an optional `--domain` filter that can only reduce what the process lists and accepts.
4. Add optional Code Mode meta-tools (`search_tools`, `describe_tool`, `invoke_tool`) that route
   through the existing publication and executor path. `invoke_tool` is read-only.
5. Add an optional agent find-tools move so a published tool outside the 10-tool shortlist remains
   reachable.
6. Keep the current command line, the current agent config, and every current test working.

### 1.2 Non-goals

- No network listener, HTTP MCP endpoint, or remote transport.
- No child process per domain, supervisor, or process pool.
- No Vault or secret-store integration.
- No arbitrary code execution, no `eval`, no client-supplied code.
- No writes through `invoke_tool`.
- No fixed cross-tenant taxonomy such as orders/customers/billing.
- No hard cap on the number of published tools.
- No change to `services/tools/tools_service/executor.py` or the connector/credential model.
- No change to the agent's action gate order, identity rules, ownership checks, policy checks,
  confirmation, or result verification.
- No touching `tool_generation_mcp/` (the excluded legacy copy), the repository-root untracked
  `redteam_*.json` / `scan.json`, `Docs/reports/george_weekly/`, or the delivered V4/V5 ZIPs and
  their reports. These are not cleanup candidates; leave them exactly as found.

### 1.3 Invariants that must stay true

1. **The publication is the enforcement boundary.** Every list and call re-checks the publication
   through `check_publication`. A domain filter never replaces that check.
2. **The identity is fixed at process start.** No argument, meta-tool, search result, or domain can
   choose a customer, identity, credential, or connector.
3. **The model proposes, code decides.** The agent's planner never executes a tool; `LookUp` and
   `ProposeAction` still run the existing checks.
4. **Reads are not writes.** `invoke_tool` refuses a write tool and sends no request.
5. **Fail closed.** Unknown domain, unknown tool, missing publication, stale evidence, or a malformed
   meta-tool request produces no side effect.
6. **Default-off for the flags.** Phases 4-8 are inert unless their flag is set: without
   `--domain`/`--code-mode`/`AGENT_TOOL_SEARCH` the tool list, the calls and the agent menu behave as
   at `c1fb4d5`. Phase 2 is the one deliberate exception: it adds the domain keys to `_meta.tools` and
   the `domain_id` column to every new publication, additively, with no flag (§10.3).
7. **No secret in metadata, logs, or search results.** Domain labels and tool descriptions are not
   secrets; connector credentials and customer values never enter the gateway.
8. **No public schema break.** New keys are additive. `_meta.tools` is an extension point already;
   adding `domain`, `domain_label`, `domain_source`, and `domains` does not change required fields.

---

## 2. Target architecture

### 2.1 Topology

```
agent or another local MCP client
            |
            | stdio JSON-RPC (unchanged)
            v
+--------------------------------------+
| tools_service.mcp_server             |
|   McpGateway                         |
|     - initialize / tools/list        |
|     - tools/call                     |
|     - optional meta-tools            |
+------------------+-------------------+
                   |
                   v
+--------------------------------------+
| DomainRegistry (in process)          |
|   orders     -> DomainModule         |
|   customers  -> DomainModule         |
|   general    -> DomainModule         |
+------------------+-------------------+
                   |
                   v
+--------------------------------------+
| Publication (existing)               |
|   published_tools / invoke_published |
|   check_publication                  |
+------------------+-------------------+
                   |
                   v
        executor / connector (existing)
```

A `DomainModule` is an immutable snapshot of the tool definitions in one domain. It has no
credentials, no connector, no executor, and no lifecycle. It exists to group, label, and search.
Every execution still goes through `Publication.invoke_published`.

### 2.2 Components

| Component | Responsibility | State |
|---|---|---|
| `McpGateway` | MCP handlers, native calls, optional meta-tools | configuration only |
| `DomainRegistry` | group the current published tools by `_meta.tools.domain` | rebuilt on every list |
| `DomainModule` | one domain's tool definitions and label | immutable snapshot |
| `Publication` | publication re-check, list, invoke | existing |
| `Executor` | run the artifact | existing, untouched |

`DomainRegistry` is deliberately not a cache of authority. It calls `service.published_tools(...)`
on every `tools/list`, so a disabled publication, a broken evidence chain, or a changed enforcement
configuration is visible without a restart, exactly as today. A search request also calls
`published_tools(...)` (or reuses the result of the immediately preceding list within the same
request); it never trusts a stale list to authorize a call.

### 2.3 Request flows

**Native list**

1. `McpGateway.list_tools()` calls `DomainRegistry.reload()`.
2. The registry calls `service.published_tools(business_id, identity, production, domain=only)`.
3. Each tool definition already carries `meta.tools.domain`.
4. The registry groups the definitions and returns them in the same order as today, grouped by
   domain for internal use.
5. If Code Mode is on, the gateway appends the three meta-tool definitions.

**Native call**

1. `McpGateway.call_tool(name, arguments, context, key)`.
2. If `name` is a meta-tool, handle it (section 4.4).
3. Otherwise call
   `service.invoke_published(business_id, identity, name, arguments, context, key, production, domain=only, channel="mcp_stdio")`.
4. `Publication` resolves the publication, checks the domain filter (if any), re-checks the
   publication through `run_sandbox`, and returns the normal envelope.
5. The MCP layer wraps the envelope exactly as today.

**Code Mode search**

1. `search_tools(query, domain?, limit?)`.
2. The gateway lists the current tools for this process (same identity, same domain filter).
3. It ranks names, titles, descriptions, domains, and kinds. It returns a bounded list of
   `{name, title, domain, kind, description, score}`.
4. No execution, no publication change, no audit execution row. A log line records the query length
   and result count, not the query text (it may contain customer data).

**Code Mode invoke**

1. `invoke_tool(name, arguments)`.
2. The gateway resolves the tool in the current list.
3. If the tool is a write (`annotations.read_only_hint is False`), it returns a `rejected` envelope
   with `code_mode_read_only` and sends no request.
4. Otherwise it calls
   `service.invoke_published(business_id, identity, name, arguments, context, key, production,
   domain=self.domain, channel="mcp_code_mode")`, with the production context/key when the process
   is a production process.
5. The result is the ordinary execution envelope.

### 2.4 Domain model

A domain is a **label**, not a permission. It answers "which business area does this tool belong
to?" It does not answer "who may call it?" That question stays with the publication, the fixed
identity, and the executor's access enforcement.

A publication has:

- `domain_id`: the primary domain, a slug derived from the first step's area. Persisted in
  `publications.domain_id`.
- `domain_label`: the human label, from the area name or tag label. Computed, not persisted.
- `domains`: every domain the tool's operations touch, in step order, slugged. Computed, not
  persisted.
- `domain_source`: `areas` when a saved `spec_areas` row supplied the name, `tags` when the API's
  own groups did, `fallback` when no specification/area could be resolved, `stored` when only the
  persisted `domain_id` was available.

A tool that spans domains is listed in every domain it touches for discovery, but its persisted
`domain_id` is the primary domain. Section 14.1 records this decision (decided 2026-12-01) and is
implemented in phase 2.

---

## 3. Data model and migration

### 3.1 Migration 11: `publication_domains`

Append to `services/tools/tools_service/persistence/migrations/versions.py`:

```python
def publication_domains(conn):
    existing = {row[1] for row in conn.execute("PRAGMA table_info(publications)")}
    if "domain_id" not in existing:
        conn.execute("ALTER TABLE publications ADD COLUMN domain_id TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS publications_domain "
        "ON publications(business_id, domain_id, status)"
    )
```

Add to `MIGRATIONS`:

```python
(11, "publication_domains", publication_domains),
```

Why this shape:

- `ALTER TABLE ... ADD COLUMN` is used directly instead of the existing `columns(...)` helper
  because the same migration also creates an index. The helper is fine for column-only migrations.
- The column is nullable. Existing rows keep `NULL` and are derived at read time. No startup write,
  no long migration, no data rewrite.
- The index is on `(business_id, domain_id, status)`, which matches the likely filter:
  "published tools of this business in this domain". The first implementation filters after
  derivation in Python because old rows have `NULL`; the index makes the optional backfill and a
  later SQL fast path cheap. `publications_active_tool` still serves name lookups.
- Listing with `domain=` and no backfill loads each row's artifact to derive the label. For a
  published row that is the same artifact load `publication_view` already does; a disabled row also
  needs one, so the list does one load per row and no new query shape. After a backfill, a SQL
  predicate can be added without changing the API.
- The migration is append-only. Do not edit migrations 1-10.

Update `services/tools/tests/test_migrations.py`:

- the fresh-schema column assertion includes `"domain_id"` in `publications`;
- the upgrade test compares `schema(old) == schema(fresh)` and therefore covers the new column and
  index automatically;
- add an explicit assertion that `publications_domain` exists in `sqlite_master`.

### 3.2 Existing rows

Existing publications have `domain_id IS NULL`. They are not broken:

- `Publication.publication_view` derives the domain from the artifact content when the column is
  `NULL`.
- `published_tools` and `invoke_published` use the same derivation for filtering.
- A backfill command (phase 8) can write the derived value for reporting and for faster future
  lists. The `backfill()` function exists since phase 2; the backfill is optional for correctness.

### 3.3 Why not a domain table

A separate `domains` table would add a join, a lifecycle (create/rename/delete), and a referential
integrity problem for a label that is derived from another record. The label is a projection of the
artifact's operations and the specification's areas. Persisting the resolved slug on the
publication is enough. If a future feature needs per-domain policy, it can add a table then.

---

## 4. Tools service changes, file by file

### 4.1 New: `services/tools/tools_service/domains.py`

Purpose: derive, compare, and backfill domain labels. No MCP, no HTTP, no executor.

Public surface:

```python
FALLBACK_DOMAIN = "general"
MAX_DOMAIN_ID = 64

@dataclass(frozen=True)
class DomainInfo:
    primary: str          # slug, e.g. "order-management"
    label: str            # human label, e.g. "Order management"
    all: tuple[str, ...]  # every domain the tool touches, primary first
    source: str           # "areas" | "tags" | "fallback" | "stored"
    def matches(self, wanted: str) -> bool: ...
    def meta(self) -> dict: ...

def slug(text: str) -> str: ...
def for_content(store, content: dict, spec_id: str | None = None, memo: dict | None = None) -> DomainInfo: ...
def for_publication(store, building, row, content: dict | None = None, memo: dict | None = None) -> DomainInfo: ...
def backfill(store, building, business_id: str | None = None, apply: bool = False) -> list[dict]: ...
```

`matches(wanted)` slugs the input and compares it against `all`, so `orders`, `Orders`, and
`--domain Orders` behave the same. An empty or unknown value matches nothing. `meta()` returns
`dict(domain=primary, label=label, source=source, all=list(all))`, the exact shape
`publishing.tool` consumes. **`meta()` is an internal object, not the wire object**: `publishing.tool`
renames as it builds `_meta.tools`, so the wire keys are `domain`, `domain_label`, `domain_source`,
`domains` (`label` -> `domain_label`, `all` -> `domains`). The publication view uses the same wire
names plus `domains`. Do not emit `DomainInfo.meta()` directly to a client.

`memo` is an optional per-call dict keyed by `(proposal_id, version)`; it caches the resolved
specification and area map so a `tools/list` of several tools from the same proposal does not
re-read the same two rows per tool. It is never shared across requests.

Derivation algorithm:

1. `content["steps"]` gives `operation_id`s in order.
2. Resolve `spec_id` from the argument, else `content["source"]["spec_id"]` (the artifact's own
   record of the specification it was compiled against), else
   `SELECT spec_id FROM versions WHERE proposal_id=? AND version=?` using
   `content["proposal"]["id"]` and `["version"]`.
3. Load `specifications.inventory` (JSON) for that `spec_id`.
4. Read `spec_areas` for that `spec_id`. Its `content` is a JSON object
   `{"areas": [{"id", "name", "group_keys", ...}], "error": ...}`, not a bare list.
   - If present, build `{group_key: area_name}` from every area's `group_keys`. When the row has a
     non-empty `selected` list, build the map only from the areas whose `id` is selected; otherwise
     from every area.
   - If the row is absent or unreadable, the map is empty and every step takes the tag/path label in
     step 6. There is no separate `base_groups` lookup; `areas.label(group)` is the fallback.
5. Build `{operation_id: group_key}` with `areas.assignments(inventory)`.
6. For each step's operation, resolve the area name. If the group has no area, use
   `areas.label(group)`.
7. Deduplicate names in step order. The first is the primary. The tool's `source` describes the whole
   derivation: `areas` only when every resolved name came from the saved area row, otherwise `tags`
   as soon as any step fell back to an API tag.
8. Slug every name for `all`; slug the primary for `domain_id`. Slug collisions keep the first name
   in step order and log `publication_domain_merged`.
9. If there is no spec, no inventory, or no step operation, return
   `DomainInfo(FALLBACK_DOMAIN, "General", (FALLBACK_DOMAIN,), "fallback")`.
10. If names exist but none has a non-empty ASCII slug, return the `general` id with the first
    original (Unicode) label and source `fallback`; never discard the owner's label.

`slug` rules:

- ASCII lowercase, `[a-z0-9-]`, collapse runs, trim, cap at 64.
- Use `unicodedata.normalize("NFKD", text)` and drop non-ASCII marks before the regex, so an
  Arabic-only area label falls back to `general` rather than producing an empty or unstable ID.
  The human `label` keeps the original Unicode.
- If two names slug to the same ID, merge them and log `publication_domain_merged`. The first name in
  step order wins. Do not append `-2` silently; a merged domain is easier to explain than a hidden
  duplicate.
- Never use the label as a SQL identifier or a file path. All SQL is parameterized.

`for_publication`:

- If `row["domain_id"]` is set, use it as primary. If content is available, compute `all` and
  `label`; otherwise use a title-cased form of the slug and source `stored`. The returned `all`
  always starts with the persisted primary, even when a recomputation disagrees; a disagreement is
  logged (`publication_domain_stale`) but never changes the stored value on a read path.
- If `row["domain_id"]` is `NULL`, load the artifact content through `building.artifact(...)`
  (the caller may pass it to avoid a second load) and call `for_content`.
- If the artifact cannot be loaded (deleted or unreadable), return the stored slug with source
  `stored`, or `general` when there is none. A read path must never raise because a label is
  unavailable.
- Never write. A read path must not mutate the database.

`backfill`:

- Iterate publications with `domain_id IS NULL` (optionally filtered by `business_id`).
- Derive with `for_publication`.
- With `apply=True`, `UPDATE publications SET domain_id=? WHERE id=? AND domain_id IS NULL`.
- Return `[{id, tool_name, domain, label, source, applied}]` for the operator.
- A CLI entry point at the bottom of the module (phase 8):
  `python -m tools_service.domains --database ... [--business-id ...] [--apply]`.
  It uses the same `Settings`/`Store` construction as `mcp_server.main`, but only for this command.
  Phase 2 ships the function without a CLI. The command fills only `NULL` rows; it cannot relabel an
  existing row. To pick up an area rename, republish the tool.

### 4.2 `services/tools/tools_service/services/publication.py`

Changes:

1. Import `domains`.
2. `publication_view(row)`:
   - capture the artifact dict that `check_publication` already returns when the row is published
     (`content = art["content"]`) instead of loading it twice; for a disabled row pass `None`;
   - compute `info = domains.for_publication(self.store, self.building, row, content=content)`;
   - add `domain=info.primary`, `domain_label=info.label`, `domain_source=info.source`, and
     `domains=list(info.all)` to the returned dict (note: `_meta.tools` uses the key `label` inside
     `DomainInfo.meta()`; the publication view uses `domain_label`, matching the API naming);
   - Keep `status`, `effective_status`, `execution_enabled`, `production_ready`, and
     `production_activation` exactly as they are.
3. `publish(aid, submission)`:
   - compute `info = domains.for_content(self.store, c)` before the insert;
   - add `domain_id` to the `INSERT INTO publications(...)` column list and values;
   - keep the rest of the insert and the idempotent active-publication behavior unchanged.
4. `publications(business_id=None, artifact_id=None, domain=None)`:
   - optional filter after `publication_view`; default `None` returns everything.
   - the input is slug-normalized with `domains.slug`, so `domain="Order Management"` matches
     `order-management`, exactly like `DomainInfo.matches`.
5. `published_tools(business_id, identity, production=False, domain=None)`:
   - create one `memo = {}` per call;
   - after `check_publication`, compute
     `info = domains.for_publication(self.store, self.building, row, content=c, memo=memo)`.
     This makes a persisted `domain_id` win over a recomputation, so an area rename does not
     silently relabel a published tool;
   - if `domain is not None and not info.matches(domain)`, skip;
   - pass `domain=info.meta()` to `publishing.tool(...)`.
6. `invoke_published(..., production=False, domain=None, channel="mcp_stdio")`:
   - after resolving `pub` and before `run_sandbox`, if `domain is not None`, compute
     `info = domains.for_publication(self.store, self.building, pub)` with no pre-loaded content and
     refuse with `AppError("tool_not_published", ...)` when `not info.matches(domain)`. Letting
     `for_publication` load the artifact keeps its defensive `except`: a missing or corrupt artifact
     must answer "not published in this domain", never surface an artifact error. The existing
     `run_sandbox` re-check still runs.
   - put `channel` in the `audit` dict instead of the hard-coded `"mcp_stdio"`.
   - Keep the positional order: the new parameters are keyword-with-default at the end. Existing
     callers that pass `production` positionally continue to work.

Why `tool_not_published` for an out-of-domain call: it is the same 404 the client already sees for a
disabled or unknown tool. A distinct `domain_mismatch` would confirm that a tool exists elsewhere,
which is unnecessary information. The agent already maps `tool_not_published` to
`TOOL_NOT_PUBLISHED`.

### 4.3 `services/tools/tools_service/publishing.py`

Change `tool(pub, content, domain=None)`:

- keep every existing key and the exact description construction;
- add to `meta`:
  ```python
  def tool(pub, content, domain=None):
      ...
      info = domain or {}
      slug = info.get("domain") or pub.get("domain_id") or "general"
      meta.update(
          domain=slug,
          domain_label=info.get("label") or slug.replace("-", " ").title(),
          domain_source=info.get("source") or "fallback",
          domains=list(info.get("all") or [slug]),
      )
      return dict(name=..., title=..., description=..., **tool_schemas(content),
                  annotations=..., meta={"tools": meta})
  ```
  (`pub` is a dict at every call site: `Store.all/one` return `dict(row)`.)
- Do not change `name`, `title`, `description`, `input_schema`, `output_schema`, `annotations`, or
  the existing meta keys. Tests in `test_mcp_stdio.py` assert several of those; they must not need
  edits beyond an optional domain assertion.
- Do not add domain to the execution `envelope`. The result schema is a wire contract; the tool
  definition is where discovery metadata belongs.

### 4.4 New: `services/tools/tools_service/mcp_gateway.py`

Purpose: the in-process gateway. It replaces the handler bodies that currently live in
`mcp_server.py`, without changing the protocol.

Phase 3 built the native part only: `DomainModule`, `DomainRegistry.reload/tools/find`,
`McpGateway` with `list_tools`/`call_tool`, and the `mcp_gateway_start`/`mcp_gateway_list` logs. Phase
5 adds the `META_TOOLS`/`META_LIMIT` constants, `DomainRegistry.search`, the `code_mode` parameter and
the meta-tool handlers below. They are off by default and enabled by `--code-mode`.

Public surface:

```python
META_TOOLS = ("search_tools", "describe_tool", "invoke_tool")
META_LIMIT = 25

@dataclass(frozen=True)
class DomainModule:
    domain: str
    label: str
    source: str
    tools: tuple[dict, ...]

class DomainRegistry:
    def __init__(self, service, business_id, identity, production=False, only=None): ...
    def reload(self) -> list[DomainModule]: ...
    def tools(self) -> list[dict]: ...
    def find(self, name: str) -> dict | None: ...
    def search(self, query: str, domain: str | None, limit: int) -> dict: ...

class McpGateway:
    def __init__(self, service, business_id, identity, production=False, domain=None, code_mode=False): ...
    def list_tools(self) -> list[dict]: ...
    def call_tool(self, name, arguments, context=None, idempotency_key=None) -> dict: ...
```

Implementation notes:

- `DomainRegistry.reload()` calls
  `service.published_tools(business_id, identity, production, domain=only)` once and groups by
  `tool["meta"]["tools"]["domain"]`. A missing key becomes `general`.
- Every request that needs the list calls `reload()`: `list_tools`, and each meta-tool handler
  (`search_tools`, `describe_tool`, `invoke_tool`). No registry snapshot survives a request, so a
  disabled publication, a changed read-only annotation, or a new publication is visible immediately
  and `invoke_tool` never trusts a stale definition. This costs one publication re-check per
  meta-tool call, which is the same cost a native `tools/call` already pays.
- `DomainModule` is a frozen dataclass. Do not store `Publication`, `Service`, or settings on it.
- `McpGateway.list_tools()` returns the native definitions in the same order as
  `published_tools` (grouping must not reorder the flat list), then the meta-tools when enabled.
- `McpGateway.call_tool()`:
  - meta-tool names are handled first; each meta-tool handler catches `AppError` itself and returns
    a `publishing.rejected(pub, exc)`-shaped envelope with `tool_not_published` for an unknown name,
    so one error code does not have two wire shapes. Only a **native** name may propagate
    `AppError` to `mcp_server.py`, which already converts `tool_not_published` into
    `MCPError(INVALID_PARAMS, ...)`.
  - native names go to `service.invoke_published(...)` with `domain=self.domain` and
    `channel="mcp_stdio"`;
  - `invoke_tool` calls `service.invoke_published(..., domain=self.domain, channel="mcp_code_mode")`
    explicitly, so the execution row records the Code Mode channel; `search_tools` and
    `describe_tool` never call the service and write no execution row.
  - a `--domain` process may not be widened by a `domain` argument: `DomainRegistry.search` filters
    the already-scoped `tools()` and ignores (or rejects) any `domain` outside `only` one.
- Search scoring is deterministic and explainable:
  - exact name match: 100;
  - name starts with the query: 60;
  - each query token in the name: 15;
  - each token in the title: 8;
  - each token in the domain/label: 5;
  - each token in the description: 2;
  - read tools get +1 (cheap to show), write tools get +0.
  - Break ties by name.
- Tokenization: lowercase, split on non-alphanumeric characters. Keep it simple; do not add a
  stemming library.
- If `query` is empty (allowed by the schema for "list all"), return a page of tools sorted by
  domain then name, score 0. The request takes `offset` (default 0) and the response returns
  `next_offset` when more exist, so a client can page through a domain instead of receiving every
  native definition in one `tools/list`.
- The search response includes `total`, `truncated`, `next_offset`, and `hint` when no token matched.
  The hint is a fixed sentence; it never includes customer data.
- `describe_tool` returns the full native definition for one tool, including its `_meta.tools`, or a
  rejected envelope with `tool_not_published`.
- `invoke_tool` does not validate the target tool's `arguments` itself; the normal
  `service.invoke_published` path does. It validates only its own wrapper (`name` string,
  `arguments` object) as described below. It refuses unless the definition is conservatively
  read-only: every step's method is `GET`/`HEAD`/`OPTIONS` **and** every step's `effect` is `read`
  (see §7.2). If the annotation is missing or any step fails that check, treat the tool as a write
  (fail closed).
- That hint must be the one `publishing.tool` derived from the artifact's step effects
  (`read_only_hint=not writes`, the `annotations=dict(...)` expression in `publishing.tool`). Never
  trust an annotation sent by the caller: the gateway builds the tool definition itself from
  `service.published_tools`, so there is no path for a caller to supply one. A test must prove a
  forged `annotations` or `_meta` in the request changes nothing.

Meta-tool definitions (all three are fixed; no dynamic schema):

```json
{
  "name": "search_tools",
  "title": "Search published tools",
  "description": "Find published tools by name, title, description, or domain. Read-only: returns tool summaries, never executes one.",
  "input_schema": {
    "type": "object",
    "properties": {
      "query": {"type": "string", "maxLength": 200, "default": ""},
      "domain": {"type": "string", "maxLength": 64},
      "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
      "offset": {"type": "integer", "minimum": 0, "default": 0}
    },
    "additionalProperties": false
  },
  "annotations": {"read_only_hint": true}
}
```

```json
{
  "name": "describe_tool",
  "title": "Describe a published tool",
  "description": "Return the input schema, output schema, annotations, and publication metadata of one published tool. Read-only.",
  "input_schema": {
    "type": "object",
    "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 128}},
    "required": ["name"],
    "additionalProperties": false
  },
  "annotations": {"read_only_hint": true}
}
```

```json
{
  "name": "invoke_tool",
  "title": "Invoke a published read tool",
  "description": "Run one published read tool through the same publication and executor checks as a native call. Write tools are refused. Read-only.",
  "input_schema": {
    "type": "object",
    "properties": {
      "name": {"type": "string", "minLength": 1, "maxLength": 128},
      "arguments": {"type": "object", "default": {}}
    },
    "required": ["name"],
    "additionalProperties": false
  },
  "annotations": {"read_only_hint": true}
}
```

Meta-tool argument validation is done by the gateway, not assumed from the schema: the low-level
MCP `Server` passes `arguments` through without validating `input_schema`. `McpGateway.call_tool`
checks each meta-tool before doing any work:

- `search_tools`: `query` must be a string of at most 200 characters (missing = `""`); `domain`, if
  present, a string of at most 64 characters; `limit`, if present, an integer 1-25 (default 10);
  `offset`, if present, an integer of at least 0 (default 0).
- `describe_tool` / `invoke_tool`: `name` must be a non-empty string of at most 128 characters;
  `arguments`, if present, must be a JSON object.
- A failure returns a `rejected` envelope with `invalid_arguments`, never an exception and never a
  database write.

Meta-tool envelopes use the existing shape so `mcp_server.result()` continues to work:

```python
def meta_envelope(tool, output=None, status="succeeded", error=None, message=None):
    return dict(status=status, output=output if status == "succeeded" else None, error=error,
                message=message, execution_id=None, writes=[], tool=tool, publication_id=None,
                artifact=None, environment=None, production_ready=False)
```

A write through `invoke_tool` returns:

```python
meta_envelope("invoke_tool", status="rejected",
              error=dict(code="code_mode_read_only",
                         category="permission_denied",
                         message="invoke_tool runs read tools only; no request was sent"),
              message="This tool changes data; use a native call or the agent's action gates.")
```

Do not add `code_mode_write` or any flag that allows writes. A future write design needs its own
review because it would bypass the agent's confirmation and policy gates; it is not part of this
plan.

### 4.5 `services/tools/tools_service/mcp_server.py`

Phase 3 implements items 1-2 and the startup/list logs. Phase 4 implements `--domain` (item 3, the
domain part), the domain startup fields and the empty-domain warning (item 4, the domain part), and
item 6. Phase 5 implements `--code-mode` (item 3, the Code Mode part) and item 5; the flag is opt-in
and off by default.

Changes:

1. Import `McpGateway`.
2. `build_server(service, business_id, identity, production=False, domain=None, code_mode=False)`:
   - create `gateway = McpGateway(...)`;
   - `list_tools` calls `await anyio.to_thread.run_sync(gateway.list_tools)` (the registry does
     database and artifact I/O; keep it off the event loop, exactly as the current handler does);
   - `call_tool` computes `context, key` as today, then calls
     `await anyio.to_thread.run_sync(lambda: gateway.call_tool(params.name, params.arguments, context, key))`;
   - keep the existing `AppError` handling, the unexpected-exception envelope, and the log line;
   - keep `Server("ticket-easy-tools", version="0.1.0", ...)` and the existing instructions,
     appending one sentence when `domain` or `code_mode` is set.
3. `main(argv=None)` adds:
   - `--domain` (optional): serve only this domain. Normalize it with `domains.slug`; if the result
     is empty (for example punctuation only), exit with a parser error. Do not require that
     publications or that domain already exist: an empty list is a valid state before the first
     publication, and a typo shows an empty list plus the startup log line.
   - `--code-mode` (optional): enable the meta-tools. Compute
     `code_mode = args.code_mode or settings.mcp_code_mode` (the CLI wins); the environment switch
     is `TOOLS_MCP_CODE_MODE=1`.
   - keep `--business-id`, `--identity`, `--database`, `--connectors`, `--sandbox-hosts`,
     `--context-from-client` exactly as they are.
4. Log startup fields:
   `log.info("mcp_gateway_start business_id=%s identity=%s production=%s domain=%s code_mode=%s",
   ..., domain or "*", code_mode)`. When a requested domain matches no published tool while other
   domains do, log `mcp_gateway_domain_empty domain=<domain> known=<count>` once, so a typo is
   visible without making startup fail.
5. `--domain` and `--code-mode` compose, and the scope wins:
   - `tools/list` returns the native tools of that domain plus the three meta-tools;
   - `search_tools` searches only that domain's tools, and a `domain` argument cannot widen the
     process scope;
   - `describe_tool` / `invoke_tool` for a name outside the scope returns the existing
     `tool_not_published` reason, whose message names the scope:
     `"<name> is not published in this process's domain (<domain>)"`. Do not invent a new error
     code: an existing client already handles `tool_not_published`, and a second code would be one
     more thing every client must learn.
   - a process without `--domain` behaves as `*`.
6. Do not validate the domain against the database at startup. An empty domain is a valid state
   before the first publication; a typo shows an empty list plus the empty-domain warning, which is
   safe and visible in the log.

`build_server` keeps its first four positional parameters and adds the new ones at the end, so any
existing test or script that imports it still works.

### 4.6 `services/tools/tools_service/config.py`

Add one setting:

```python
mcp_code_mode: bool = False           # TOOLS_MCP_CODE_MODE
```

`domain` is a CLI-only setting because it is per process, not a global service setting. The
`--code-mode` flag and `TOOLS_MCP_CODE_MODE` set the same value; the CLI wins.

Do not add a write flag.

### 4.7 `services/tools/tools_service/service.py`

Delegate the new parameters:

```python
def publications(self, business_id=None, artifact_id=None, domain=None):
    return self.publishing.publications(business_id, artifact_id, domain)

def published_tools(self, business_id, identity, production=False, domain=None):
    return self.publishing.published_tools(business_id, identity, production, domain)

def invoke_published(self, business_id, identity, name, arguments, context=None,
                     idempotency_key=None, production=False, domain=None, channel="mcp_stdio"):
    return self.publishing.invoke_published(
        business_id, identity, name, arguments, context, idempotency_key,
        production, domain, channel,
    )
```

Keep the existing facade behavior and method names.

### 4.8 `services/tools/tools_service/services/promotion.py`

The production publication insert at the promotion path must also persist a domain. The artifact's
content already records the specification it was compiled against, so no extra lookup is needed:

```python
info = domains.for_content(self.store, pc)
```

`for_content` resolves `content["source"]["spec_id"]` first and only then falls back to the
`versions` row, which is the same resolution the sandbox path uses. Do not pass `spec_id` from
`proposals.view` here; the source record is the artifact's own statement of what it was built from.

Then add `domain_id` to the `INSERT INTO publications(...)` column list and values. A production
publication created before this change has `NULL` and is derived at read time.

Do not change the promotion checklist, the smoke test, or the rollback behavior.

### 4.9 `services/tools/tools_service/api/artifacts.py` and the web page

- `GET /api/v1/publications` accepts an optional `domain` query parameter and passes it to
  `service.publications(...)`.
- The response already returns the publication dict; the new keys appear automatically.
- The artifact page and the business tools page may show a domain badge. This is a small UI change,
  not a contract change. Do it in phase 8, after the data and the API are stable.
- Do not add a new public route for domains. A dashboard can derive the list from the
  publications response. The `?domain=` filter itself lands in phase 8.

### 4.10 Compatibility shims

- `publishing.tool(pub, content)` keeps working with two arguments. The new `domain` argument is
  optional.
- `Publication.publication_view` adds keys; it does not remove or rename any.
- `Publication.published_tools` and `invoke_published` keep their old positional behavior.
- `mcp_server.build_server` keeps its old positional behavior.
- `ToolsConfig` and `services/agent/config/tools.example.json` are untouched in phase 2.

---

## 5. Agent changes, file by file

### 5.1 `services/agent/src/agent_service/contracts/tools.py`

Add one optional field:

```python
class ToolSpec(PlugModel):
    ...
    domain: str = ""
```

`PlugModel` sets `extra="ignore"` and `frozen=True` (`contracts/base.py`), so a plug may already send
a `domain` field without breaking; `model_copy(update=...)` is the right way to set it on a frozen
model. An empty default preserves every existing construction and test.

### 5.2 `services/agent/src/agent_service/adapters/tools_catalog.py`

- `ResolvedTool` gains `domain: str | None = None` and `domains: tuple[str, ...] = ()`.
- `_resolve(...)` reads `meta = _meta(tool)` and sets:
  ```python
  domain=meta.get("domain"),
  domains=tuple(meta.get("domains") or ([meta["domain"]] if meta.get("domain") else ())),
  ```
- `_spec(tenant_id, name, resolved=None)` gains an optional resolved tool and returns a copy with
  the publication's domain:
  ```python
  def _spec(self, tenant_id, name, resolved=None):
      ...
      if bound.spec is not None:
          spec = ToolSpec.model_validate({"name": name, "capability": name, **bound.spec})
      else:
          state = self._state.get(tenant_id)
          spec = state.declared.get(name) if state is not None else None
      return spec.model_copy(update={"domain": resolved.domain or ""}) if spec and resolved else spec
  ```
  The two call sites pass what they already have: `ToolCatalog.list_tools` passes
  `state.resolved.get(name)` (the method's local `served` value, line ~239), and
  `ToolCatalog.call_tool` passes `resolved` (line ~269). The `_resolve` loop at line ~356 passes
  nothing; `_resolve` fills `ResolvedTool.domain` itself from `_meta`. The binding's own `spec` wins
  for every other field; domain is metadata from the publication, not a business declaration.
- Do not change session keying, identity resolution, result mapping, or the production process.
- If a tool has no domain in `_meta` (old server, old publication), `domain` stays `""`.

### 5.3 `services/agent/src/agent_service/domain/agent.py`

- Add:
  ```python
  class FindTools(FrozenModel):
      kind: Literal["find_tools"] = "find_tools"
      why: str = Field(default="", max_length=300)
      query: str = Field(min_length=1, max_length=200)
  ```
  The name is `find_tools`, not `search_tools`: the gateway's MCP meta-tool is `search_tools`, and
  the agent never calls it. One name per mechanism.
- Add it to `AnyMove` and `Move`; do not add it to `ENDS_THE_TURN`.
- `ToolMenuEntry` gains `domain: str = ""`.
- `AgentView` gains `tool_search: bool = False` and `domains: tuple[str, ...] = ()`.
- `ToolMenuEntry.domain` is never blank: `build_view` maps a missing or empty domain to `"general"`
  for every entry and for the summary. `ToolSpec.domain` may stay `""` internally (old builds), but
  the menu and the prompt always see a name.
- `domains` is built from the published list, not from the shortlist, so it is complete even when
  every tool of a domain was cut. It is `()` when `tool_search` is off, and the prompt renders
  nothing for it then. It is a sorted tuple of names, not counts; the planner learns that a domain
  exists, not how many tools it holds.
- A tool with no domain metadata (a client served by an older tools-service build) gets
  `domain="general"` and the whole list reports `("general",)`. Never leave it blank: a blank domain
  is invisible to the summary and to `FocusDomain`.

### 5.4 `services/agent/src/agent_service/agent/reads.py`

Three changes, all gated by `ctx.deps.tool_search`: the ranked shortlist, the menu's domain
summary, and the `find_tools` move.

**Shortlist ranking**

First, an honest note about today's behavior: `_shortlist` keeps **every read tool** and the
intent/verify tools, so above 10 tools only *write* tools outside the active intents are hidden.
Those writes are already unreachable by design, because `look_up` refuses a write and
`ProposeAction` works by intent, not by tool name. A search fallback therefore has nothing to
recover while the old shortlist is in force. The search move exists for the flag-on ranking, which
does cap reads, and for a client that reaches the gateway's meta-tools rather than the agent.

Keep `SHORTLIST_OVER = 10` and keep the old function exactly when the flag is off:

```python
def _shortlist(tools, ctx):
    allowed = [t for t in tools.values() if permissions.check_tool(ctx.tenant, t).allowed]
    if len(allowed) <= SHORTLIST_OVER:
        return allowed
    if not ctx.deps.tool_search:
        return _old_shortlist(allowed, ctx)  # the current intent + every-read behavior, unchanged
    return _ranked_shortlist(allowed, ctx)
```

`_old_shortlist(allowed, ctx)` is today's body moved verbatim, starting at
`wanted = {ctx.tenant.identity.verify_tool}` and ending with the same list comprehension. Do not
"improve" it in this phase; its exact behavior is the compatibility contract.

`_ranked_shortlist` differs from `_old_shortlist` in one deliberate way: it does **not**
unconditionally keep every read. It scores reads too, takes the top `SHORTLIST_OVER`, and relies on
the search move to reach a read that fell outside the list. That is what makes the search move
meaningful. The flag is the consent to trade an unbounded menu for a bounded one plus search.

- Always include the tenant's verification tool.
- Always include the lookup/action tools of the intents the reader found this turn.
- Score the rest:
  - +100 if the tool is one of those intent tools (already included, but keeps order stable);
  - +15 per token overlap between the tool's name/title/description/capability and the intent names
    plus the normalized customer message;
  - +8 if the tool's domain appears in the intent name or message;
  - +5 if the tool is a read;
  - +2 if the tool is the verification tool.
- Sort by score desc, then name asc, take `SHORTLIST_OVER`.
- Intent and verification tools count toward `SHORTLIST_OVER`. If they alone exceed it, include all
  of them and log a `shortlist_intent_overflow` warning: the cap is a soft target for prompt size,
  and dropping an intent tool would make an approved action unreachable through its own intent.
  That is the only case where the menu is longer than `SHORTLIST_OVER`.
- Never include a tool that `permissions.check_tool` refuses.
- If fewer than `SHORTLIST_OVER` tools scored above zero, fill with reads by name so the menu is
  never artificially short.

**Menu**

`build_view` passes `domain=t.domain` into each `ToolMenuEntry`, and
`tool_search=ctx.deps.tool_search` plus `domains=domains_of(tools)` into `AgentView`. All are
additive fields with defaults, so nothing else changes when the flag is off.

`domains_of(tools)` returns the sorted, de-duplicated domain of every **published** tool (not just
the shortlist), with `""` mapped to `"general"`. This is the summary the prompt shows, and it is
what makes a cut domain visible: the planner can see that a `refunds` domain exists even when none
of its tools scored into the top 10.

**Find-tools move**

The agent's move is local: it searches the same published list the agent already receives, through
`_tools(ctx)`. It does not call the MCP `search_tools` meta-tool and works whether or not the server
has Code Mode on. The two mechanisms answer the same question and share no code path; they are
deliberately named differently so a trace, a log line, or a test cannot confuse them.

```python
TOOL_SEARCH_LIMIT = 12
MAX_SEARCH_DESCRIPTION = 120

async def find_tools(ctx, move: FindTools) -> ReadResult:
    tools = await _tools(ctx)
    if tools is None:
        return ReadResult("the shop's tool list is not available")
    allowed = [t for t in tools.values() if permissions.check_tool(ctx.tenant, t).allowed]
    ranked = _rank_tools(allowed, move.query)
    matches = ranked[:TOOL_SEARCH_LIMIT]
    shown = [dict(name=t.name, title=t.title, description=(t.description or "")[:MAX_SEARCH_DESCRIPTION],
                  kind="read" if t.operation_kind == "read" else "write",
                  domain=t.domain or "general", arguments=t.input_schema)
             for t in matches]
    return ReadResult(json.dumps(dict(tools=shown, total=len(ranked), truncated=len(ranked) > len(matches)),
                                 ensure_ascii=False, default=str))
```

The result carries the input schema, because a name alone is not enough: the planner must be able
to build a `LookUp` whose arguments pass `arguments_match_the_schema`. Descriptions are capped so a
full 12-entry result fits `planner.MAX_RESULT_SHOWN`; `truncated` says when more matched than were
shown. Add a test that a worst-case result fits, and an end-to-end test that forms the `LookUp` from
the search result alone.

`_tools(ctx)` is the existing helper in `agent/stages.py` that returns the resolved tool map (or
`None` when the catalogue is unavailable). `find_tools` must not call the MCP `search_tools`
meta-tool; it works whether or not the server has Code Mode on.

The search returns metadata only. It never calls a tool and never reads customer data. The planner
can then emit a `LookUp` with one of the names; `look_up` still checks publication, permission,
read-only, schema, known order ids, and identity.

`_rank_tools` is a small deterministic function in `reads.py`: lowercased token overlap over name
(15), title (8), description (2), and capability/domain (5), plus the same exact-name (100) and
name-prefix (60) bonuses as the gateway scorer; sort by score desc, then name asc; no model call, no
stemming. It is a separate implementation because it ranks `ToolSpec`s rather than MCP definitions,
but the weights and tie-breaks are the same table; phase 7 adds a parity test on a shared fixture so
the two cannot drift silently.

Descriptions come from the shop's own published catalogue and are framed as data by the planner
prompt, exactly like the menu entries already shown today. Search does not add a new trust channel;
it only makes an existing catalogue entry visible when the menu was capped.

### 5.5 `services/agent/src/agent_service/agent/loop.py`

- Import `FindTools`.
- In `check_move`:
  ```python
  if isinstance(move, FindTools):
      checks.append(_check("tool_search_enabled", ctx.deps.tool_search,
                           "tool search is switched off"))
      used = sum(1 for r in ctx.agent_steps if r.move.get("kind") == "find_tools")
      checks.append(_check("tool_search_limit", used < 2,
                           "tool search was already used twice this turn"))
  ```
- Add `FindTools` to the "not done before" fingerprint group.
- In `_work`:
  ```python
  if isinstance(move, FindTools):
      return await agent_reads.find_tools(ctx, move)
  ```
- Do not add a new trace field. The existing `agent_steps` record shows the move and its result.
- When the flag is off, the move is parsed (the model may still invent it) but code refuses it with
  `tool_search_enabled`; the loop's normal refusal handling applies. This is fail-closed and does
  not change the menu.

### 5.6 `services/agent/src/agent_service/agent/planner.py` and the prompt

- In `user_prompt`, only when `view.tool_search` is true, add `tool_search`, `domains` and each
  tool's `domain` to the JSON. When the flag is off the serialized prompt is byte-identical to
  today (a test pins this):
  ```python
  payload = {"read_and_write_tools": tools, "action_intents": actions}
  if view.tool_search:
      payload.update(tool_search=True, domains=list(view.domains))
  tools=json.dumps(payload, ensure_ascii=False)
  ```
  Each menu entry gains `"domain": t.domain` only when the flag is on; adding the pydantic field
  alone does not show it to the planner.
- In `services/agent/prompts/planner_v1.md`, add one entry to the `## system` section's Moves list:
  ```
  - {"kind": "find_tools", "query": "<what you are looking for>", "why": "..."} lists published
    read tools by name or description when the one you need is not in <tools> (only when <tools>
    says tool_search is true). Then look up one of the read results. A result with kind "write" is
    reached through its action intent, not a look-up. Find tools only lists tools; it never runs one.
  ```
  The bullet is inert when `tool_search` is false.
- Do not add a new prompt file or a new placeholder. `PromptTemplate.render_user` requires every
  placeholder to be supplied; changing the JSON is safer and keeps the prompt framing tests valid.

### 5.7 `services/agent/src/agent_service/turn/context.py`, `container.py`, `config.py`

- `TurnContext` gains `focus_domain: str | None = None`. It is per-turn state, reset by the normal
  context construction (not stored on the session), so a stale focus never hides a tool on the next
  message.
- `Deps` gains `tool_search: bool = False`.
- `Settings` gains `tool_search: bool = False` with env `AGENT_TOOL_SEARCH`.
- `ENV_VARS` maps `"tool_search": "AGENT_TOOL_SEARCH"`.
- `Orchestrator.__init__` gains `tool_search: bool = False` and passes it into the `Deps(...)` it
  builds (`turn/handler.py`), because that is where `Deps` is constructed. `build_container(settings)`
  passes `tool_search=settings.tool_search` when it constructs `Orchestrator`. Tests that construct
  `Orchestrator` directly keep working because the default is `False`; they can pass the flag
  explicitly when they test it.
- Add `AGENT_TOOL_SEARCH=0` (or a commented default) to the **root** `.env.example`; the
  completeness test is `tests/unit/test_docker_files.py::test_the_root_env_example_documents_every_setting`,
  which reads the repository root file, not `services/agent/.env.example`. Adding it to the service
  file as well is optional and harmless.
- Do not add a per-tenant field. This is an operator-level rollout flag; its blast radius is every
  tenant served by that deployment, so staging uses a dedicated deployment (accepted risk, §14.8).
- Phases 6 and 7 are one deployable unit: the flag ranks the menu in phase 6 and adds the search and
  focus moves in phase 7. Do not enable it in a deployment that has only phase 6, because ranking
  would cap reads with no recovery. The phase-6 exit criteria therefore require the phase-7 moves to
  be present before the flag is turned on anywhere.

### 5.8 `services/agent/tests/fake_tools_mcp.py`

- Add optional `domain` to the fake tool `_meta.tools` so catalog tests can assert propagation. That
  is script data; no handler change is needed for domain metadata.
- If a test needs the MCP meta-tools, script them through the fake's existing `tools` + `calls`
  schema; do not add fixed handlers unless the schema cannot express the response. Never start the
  real tools service from an agent test.
- Do not add `--domain`/`--code-mode` passthrough to the fake's `main()`: the shipped agent config is
  unchanged and no agent test starts it with those flags. If one ever does, update the fake then.
- Keep the fake server's existing behavior and tool names stable.

### 5.9 Domain-scoped menu (flag-on; owned by phase 7)

This is the "G1 deterministic domain router" from Fork 6 of the concepts document. It ships in
phase 7 together with `find_tools`, behind the same flag, and is not a prerequisite for any other
phase.

- Each `ToolMenuEntry` already gains `domain`. `AgentView.domains` is built from the **published**
  list, not the shortlist, so the planner can see which domains exist even when every tool of one
  was cut.
- Add one move:
  ```python
  class FocusDomain(FrozenModel):
      kind: Literal["focus_domain"] = "focus_domain"
      domain: str = Field(min_length=1, max_length=64)
      why: str = Field(default="", max_length=300)
  ```
  `check_move` refuses a domain that is not in the view's `domains` list; the refusal names the
  available ones. `_work` sets `ctx.focus_domain = move.domain` and returns a `ReadResult` listing
  that domain's published tools by name and title only (no arguments, no descriptions). The listing
  source is the full published list for the tenant, filtered by `permissions.check_tool`, not the
  already-capped shortlist; a focus is for finding what the cap hid.
- `build_view` filters `_shortlist(...)` to `ctx.focus_domain` when it is set. The filter is a view
  concern only: `look_up` still checks publication, permission, read-only, schema, and identity, so
  a tool from another domain is still refused if the planner names it.
- `ctx.focus_domain` is per turn, not per session. A new customer message starts unfocused. This
  keeps the state machine small and avoids a stale focus that hides the right tool on the next
  message.
- Gate it with the same `AGENT_TOOL_SEARCH` flag. When the flag is off, the move is refused with
  `tool_domains_enabled`, the menu is unchanged, and nothing else differs.
- Do not add a model role, a second planner, or a specialist process for this. That is G2 in the
  concepts document and is deferred.
- Tests that phase 7 must add: an unknown `FocusDomain` is refused and names the available domains;
  a domain whose tools were all cut from the shortlist still appears in `AgentView.domains` and is
  listable after focusing; `SCHEMA_HINT` in `planner.py` is unchanged.

---

## 6. Behavior contracts

### 6.1 CLI

Existing, unchanged:

```text
python -m tools_service.mcp_server --business-id <id> --identity <name>
python -m tools_service.mcp_server --business-id <id> --identity service --context-from-client
```

New, optional:

```text
python -m tools_service.mcp_server --business-id <id> --identity <name> --domain orders
python -m tools_service.mcp_server --business-id <id> --identity <name> --code-mode
TOOLS_MCP_CODE_MODE=1 python -m tools_service.mcp_server --business-id <id> --identity <name>
```

- `--domain` without `--code-mode` lists and accepts native tools of that domain only.
- `--code-mode` without `--domain` lists every native tool plus the three meta-tools.
- Both together list the domain's native tools plus the meta-tools, and `search/invoke` see only
  that domain.
- `--context-from-client` still selects the production path; `--domain` and `--code-mode` compose
  with it. A production process with `--domain` lists only production tools of that domain.

Truth table (native tools are always re-checked per call; the scope only narrows what is offered):

| `--domain` | `--code-mode` | `tools/list` | `search_tools` sees | `tools/call` / `invoke_tool` accepts |
|---|---|---|---|---|
| no | no | every published tool | n/a | any published tool |
| yes | no | that domain's tools | n/a | that domain's tools; others `tool_not_published` |
| no | yes | every tool + 3 meta-tools | every tool | any published tool |
| yes | yes | that domain's tools + 3 meta-tools | that domain only | that domain only |

Agent side: `AGENT_TOOL_SEARCH=0` (default) leaves `_shortlist`, the menu, the move set, and the
prompt exactly as today. `AGENT_TOOL_SEARCH=1` enables ranked shortlisting, the `domains` summary,
`find_tools`, and `FocusDomain` together; there is no partial mode. Phases 6 and 7 are one
deployable unit, so the flag is not turned on until both have landed (§5.7).

### 6.2 Agent configuration

`services/agent/config/tools.example.json` is unchanged. It must keep loading and must keep working.

A new, optional example file documents the rollout without changing the schema:

`services/agent/config/tools.domains.example.json`

```json
{
  "command": [
    "../../tools/.venv/Scripts/python.exe",
    "-m",
    "tools_service.mcp_server"
  ],
  "cwd": "../../tools",
  "env": {
    "PYTHONPATH": "."
  },
  "database": "data/integration.sqlite3",
  "sandbox_hosts": "127.0.0.1:8102",
  "api_url": "http://127.0.0.1:8101",
  "builder_url": "http://127.0.0.1:8101",
  "list_timeout_s": 15,
  "call_timeout_s": 30,
  "tenants": {
    "shop_001": {
      "business_id": "<the tools service business id>",
      "identities": {
        "C-100": "alice",
        "C-101": "bob"
      },
      "tools": {
        "get_order": {
          "proposal_id": "<the tools service proposal id of the order-lookup tool>",
          "fields": {
            "order_status": "/order_details/order_status",
            "customer_id": "/order_details/customer_id"
          },
          "environments": ["live_demo"]
        }
      }
    }
  }
}
```

This file is documentation, not a new required config. The agent's `ToolsConfig` model is not
changed, and the shipped agent still starts one process per `(business, identity)`. Phase 4 ships
the flag, so `services/agent/config/tools.domains.example.json` adds `--domain <domain>` to the
`command` array; `tools.example.json` itself stays unchanged so the default keeps matching the
current binary.

Do **not** enable `--code-mode` (or `TOOLS_MCP_CODE_MODE=1`) on the process the agent starts. The
agent already receives every published tool and now reads their domains from `_meta.tools`; the
meta-tools target a separate client that cannot hold the full list. Keeping them off the agent's
process keeps that surface minimal.

The agent flag is an environment setting:

```text
AGENT_TOOL_SEARCH=1
```

Default `0`. When off, the shortlist, menu, move set, and prompt behavior are exactly today's.

### 6.3 MCP tool metadata

New keys in `_meta.tools`:

```json
{
  "domain": "orders",
  "domain_label": "Orders",
  "domain_source": "areas",
  "domains": ["orders", "customers"]
}
```

- `domain` is the primary slug and is always present.
- `domain_label` is the human label, possibly Unicode.
- `domain_source` is one of `areas`, `tags`, `fallback`, `stored`.
- `domains` is every slug the tool touches, primary first, deduplicated.
- Old clients ignore unknown meta keys. The agent reads them only when present.

### 6.4 Error semantics

| Situation | Result |
|---|---|
| Native tool unknown, disabled, stale, or outside `--domain` | `MCPError(-32602, data={"code": "tool_not_published"})`, no request |
| Meta-tool called with `--code-mode` off | `tool_not_published`, no request |
| `search_tools` bad query/limit/offset | `rejected` envelope with `invalid_arguments`, no request |
| `describe_tool` unknown name | `rejected` envelope with `tool_not_published` |
| `describe_tool` missing or non-string name | `rejected` envelope with `invalid_arguments`, no request |
| `invoke_tool` unknown name | `rejected` envelope with `tool_not_published` |
| `invoke_tool` missing name or non-object arguments | `rejected` envelope with `invalid_arguments`, no request |
| `invoke_tool` write tool | `rejected` envelope with `code_mode_read_only`, no request |
| `invoke_tool` read tool, normal failure | the normal execution envelope (`failed`, `partial`, `outcome_unknown`, ...) |
| Production `invoke_tool` without verified context | the normal `context_missing` / `context_invalid` rejection |
| Identity not mapped in the agent | `IDENTITY_NOT_MAPPED`, unchanged, nothing sent |

### 6.5 Ordering and determinism

- `tools/list` returns native tools in the same order as `published_tools` (publication time,
  then name if the repository changes). The gateway must not reorder the flat list.
- Search results are deterministic for the same list and query.
- Domain grouping is deterministic: primary first, then the remaining domains in step order.

---

## 7. Security and trust-boundary analysis

### 7.1 What the domain filter can and cannot do

`--domain` can only **reduce** the set of tools a process lists and accepts. It cannot add a tool,
grant a permission, change an identity, or bypass `check_publication`. A process started with
`--domain orders` still has the same business, identity, connector, and publication database as the
unfiltered process; it simply refuses to list or call tools outside `orders`.

This is why a domain is not an authorization boundary. If a future deployment needs hard isolation,
the correct control is a separate process with a separate identity/credential (option B), not a
domain flag.

### 7.2 Code Mode

`invoke_tool` is the only meta-tool with a side effect, and it is read-only:

- It refuses unless the definition is conservatively read-only: every step's method is
  `GET`/`HEAD`/`OPTIONS` **and** every step's `effect` is `read`. Checking the annotation alone is
  not enough, because the annotation is derived from the same `effect` field; the method check is a
  second, independent guard against a mislabelled artifact.
- If the annotation is missing or any step fails either check, it treats the tool as a write and
  refuses (fail closed).
- It re-reads the artifact named by the published definition and refuses if the artifact is missing,
  unreadable, or its current `sha256` no longer matches the published `artifact_sha256`. A definition
  that changed after it was listed therefore cannot turn a read into a write.
- It calls `service.invoke_published`, not the executor directly. The publication re-check, identity,
  schema validation, access enforcement, rate limits, and audit record all still apply.
- It cannot choose a customer, identity, credential, or connector through `arguments`. On a
  production process, the verified-customer context and idempotency key come from the outer
  request's `_meta.ticketeasy`, exactly as for a native production call; `invoke_tool` adds nothing
  and allows nothing extra.
- There is no `eval`, `exec`, `compile`, subprocess, dynamic import, or file write.
- A client cannot turn a read into a write by lying in `arguments`; the executor's artifact has fixed
  steps, and a read tool has no write step. An argument that tries to select a different operation
  is rejected by the schema.

This is a **guardrail on the meta-tool**, not a boundary against a client that can spawn the same
process and call `tools/call` natively: that client can already reach every published tool,
including writes, subject to the publication and executor checks. The real control remains the
trusted spawning client, the fixed identity, and `check_publication`; `invoke_tool` only keeps the
read-only promise of Code Mode honest.

If a future requirement needs writes through Code Mode, it must design the client-side gate order
first. A direct write would bypass the agent's confirmation, policy check, ownership check, and
result verification. That design is explicitly out of scope.

### 7.3 Search and describe

- Both list only tools the process could call: same business, identity, environment, domain, and
  publication re-check.
- They never return connector credentials, customer values, or execution outputs.
- Descriptions and labels are owner-provided data. They are already shown to the planner in the
  tool menu; the prompt framing treats them as data. Adding a domain label does not change that.
- A search query may contain customer text. Do not log it; log only its length and the result count.

### 7.4 SQL, files, and untrusted names

- Domain slugs are sanitized to `[a-z0-9-]`, capped at 64, and never interpolated into SQL. All
  queries remain parameterized.
- Domain labels and tool descriptions are stored as data and never used as file paths, module names,
  or import targets.
- The gateway does not import a module named after a domain. `DomainModule` is a data object, not a
  dynamic class. This is a deliberate defense against a malicious spec naming a domain
  `os.system`.

### 7.5 Production

- The production path is unchanged: `--context-from-client`, service credential, `_meta.ticketeasy`
  context and idempotency key, separate process, `PRODUCTION_KEY` session.
- `--domain` can filter production tools, but it cannot change the service credential or the
  verified customer context.
- Code Mode in a production process can invoke read-only production tools with the same trusted
  context. It cannot invoke a write. This is a deliberate restriction; production writes remain on
  the native path with the agent's gates.
- The existing production rate limits and auto-disable behavior are untouched.

### 7.6 Denial of service

- `search_tools.limit` is capped at 25.
- `query` is capped at 200 characters.
- The agent's `FindTools` move is capped at 2 per turn and the query at 200 characters.
- The planner loop already caps total moves and has a turn timeout; search consumes those budgets.
- `tools/list` is still bounded by the number of published tools; `--domain` and Code Mode are the
  mitigations, not a promise of constant size.

---

## 8. Tests

### 8.1 Tools service: domain derivation

New `services/tools/tests/test_domains.py`:

| Test | Asserts |
|---|---|
| `test_slug_is_stable_bounded_and_ascii` | case, punctuation, length, non-ASCII fallback |
| `test_saved_area_name_wins_over_tag` | `spec_areas` name is used; source `areas` |
| `test_tag_fallback_uses_api_groups` | no `spec_areas`; source `tags`; label from tag/path |
| `test_missing_spec_is_general` | source `fallback`; `domain_id == "general"` |
| `test_multi_area_tool_has_primary_and_all_in_step_order` | primary is first step; `all` preserves order |
| `test_only_selected_areas_name_a_tool` | a non-selected area falls back to its tag; source is tool-wide |
| `test_slug_collision_merges_without_losing_the_label` | two names, one ID; the first step-order name wins |
| `test_an_arabic_only_label_keeps_its_text_and_a_general_id` | id `general`, label keeps the Unicode |
| `test_pairing_skips_a_label_without_an_ascii_slug` | a skipped label cannot shift the primary |
| `test_matches_slugs_its_input` | label, value and `--domain` forms compare equal |
| `test_for_publication_prefers_the_stored_value` | a persisted slug wins; `all` starts with it |
| `test_for_publication_without_content_uses_the_stored_slug` | source `stored` only when nothing is readable |
| `test_a_corrupt_artifact_does_not_break_the_read_path` | a `ValueError` from the artifact load becomes a fallback |
| `test_the_missing_event_names_the_publication_only` | `publication_domain_missing` carries ids, no content |
| `test_backfill_only_touches_null_rows` | `apply=False` writes nothing; `apply=True` writes only NULL |
| `test_migration_11_upgrades_a_version_10_database` | an old database gets `domain_id` (NULL on existing rows) and the index; `schema_migrations` shows 11 |

Use a small fake store or a real `Store` with inserted specs/versions/areas. Prefer the real
`Store` for the query path; `tests/test_migrations.py` already shows the pattern.

### 8.2 Tools service: publication behavior

New `services/tools/tests/test_publication_domains.py`:

| Test | Asserts |
|---|---|
| `test_publish_persists_domain_id` | new row has the derived slug; `domain_label`/`domain_source`/`domains` in the view |
| `test_a_disabled_publication_still_reports_its_domain` | a disabled row keeps its label |
| `test_published_tools_carry_domain_and_filter_by_it` | `_meta.tools` keys; list filters by slug/label |
| `test_invoke_published_refuses_outside_domain` | `tool_not_published`; backend request count unchanged |
| `test_an_old_row_without_a_domain_derives_on_the_read_path` | a `domain_id IS NULL` row derives through the view and the list filter |
| `test_a_missing_artifact_with_no_stored_domain_refuses_the_call` | a missing artifact answers `tool_not_published`, not an artifact error |
| `test_publishing_tool_merges_domain_meta` | every pre-existing meta key survives; domain keys are additive |

Promotion-domain persistence is asserted in `services/tools/tests/test_production.py` (the existing
promotion test gains the `domain`/`domain_source` assertion and the stored column check).

Use the existing `helpers.publication` and `helpers.desk` fixtures where possible. Do not add a new
fixture provider.

### 8.3 Tools service: MCP stdio

New `services/tools/tests/test_mcp_gateway_stdio.py`, using the real SDK client and the real server
process like `test_mcp_stdio.py`. Its `desk`/`session`/`free_port` helpers are module-local today:
move them to `services/tools/tests/helpers/` first (or import them), rather than copying the
subprocess fixture.

Fixture recipe for the multi-domain and 30-tool cases, so acceptance 5/7/8 are executable rather
than prose: a helper that publishes N proposals/artifacts for one business and identity through the
existing sandbox path, with tags chosen to produce 3 domains, and a typed `free_port` uvicorn
fixture. Define the expected counts in the test (30 tools, 3 domains, 11 reads) instead of relying
on a tenant that happens to be large: no current tenant has 11+ **allowed** reads, so
`_shortlist`'s `> SHORTLIST_OVER` branch is otherwise never exercised.

| Test | Asserts |
|---|---|
| `test_no_flags_is_unchanged` | the tool list and a native call match the baseline; no meta-tools |
| `test_domain_filter_lists_only_its_tools` | `--domain` list; `tools/list` names |
| `test_domain_filter_refuses_a_native_call_outside` | `MCPError` `tool_not_published`; no backend request |
| `test_domain_filter_does_not_change_identity` | Alice still sees Alice's tools; Bob still sees Bob's |
| `test_code_mode_lists_the_native_tools_then_the_meta_tools` | names and `read_only_hint` |
| `test_search_finds_and_pages_without_executing_anything` (unit) | query match; bounded, paged result; no execution |
| `test_search_and_describe_return_published_tools_without_executing` (stdio) | input schema and `_meta.tools`; request count unchanged |
| `test_invoke_read_runs_through_the_publication_and_records_its_channel` | one backend execution; envelope matches a native call; audit channel |
| `test_invoke_write_is_refused_without_a_request` | `code_mode_read_only`; request count unchanged |
| `test_invoke_fails_closed_when_the_annotation_and_the_artifact_disagree` (unit) | forged annotation, non-read step, or hash mismatch is refused |
| `test_a_disabled_publication_disappears_from_search_and_invoke` | disable, then both fail; no restart |
| `test_code_mode_off_refuses_meta_tool_names` | `tool_not_published` |
| `test_native_unknown_is_an_mcp_error_and_meta_unknown_is_an_envelope` | the two wire shapes for the same code |
| `test_invoke_read_runs_through_the_publication_and_records_its_channel` | the audit/execution row says `mcp_code_mode` |

`services/tools/tests/test_mcp_stdio.py` already gained the wire assertion in phase 2
(`tool.meta["tools"]["domain"]` and the `domain_source` value); do not duplicate it.

### 8.4 Tools service: authorization matrix

Extend `services/tools/tests/test_authorization_matrix.py`:

- a code-mode `invoke_tool` call with `identity`, `token`, or a context field in `arguments` is
  rejected exactly like a native call;
- a code-mode `invoke_tool` cannot call a tool from another business or a disabled publication;
- a code-mode `search_tools` result never includes a tool from another identity's process;
- a write through `invoke_tool` is refused and leaves the backend unchanged.

The file's `ROWS` list is a contract with `Docs/reports/security_v5/authorization_matrix.md`:
`test_every_matrix_row_is_in_the_coverage_table` fails if a row id is missing from that document. Add
the new row ids to both the test list and the document. This is additive; do not renumber or remove
the existing V5 rows.

### 8.5 Agent: catalog and contract

Extend `services/agent/tests/unit/adapters/test_tools_catalog.py`:

- a `_meta.tools.domain` on the fake server becomes `ToolSpec.domain`;
- a missing domain becomes `""`;
- `_meta.tools.domains` is preserved on `ResolvedTool`;
- existing binding, ambiguity, environment, and result-mapping tests are unchanged.

Extend `services/agent/tests/unit/contracts/test_tools.py` (or the nearest contract test):

- `ToolSpec(name="x", capability="x", operation_kind="read")` still validates without `domain`
  (`operation_kind` is required today; show it in the example);
- `ToolSpec(..., domain="orders")` round-trips.

### 8.6 Agent: shortlist and search

New `services/agent/tests/unit/agent/test_tool_search.py`:

| Test | Asserts |
|---|---|
| `test_shortlist_is_unchanged_when_the_flag_is_off` | the exact old list for an 11+ tool tenant, including every read |
| `test_ranked_shortlist_keeps_intent_tools` | intent tools and verify tool always included |
| `test_ranked_shortlist_caps_the_menu_at_ten` | at least 10 allowed tools: at most 10; exactly 10 when no intent overflow |
| `test_ranked_shortlist_intent_overflow_is_the_only_overflow` | intent/verify tools alone over 10 are all kept |
| `test_ranked_shortlist_prefers_a_domain_matched_read` | a read whose domain matches an intent outranks an unrelated read |
| `test_ranked_shortlist_is_deterministic` | same input, same order |
| `test_search_recovers_a_read_cut_by_ranking` | the 11th read is found by query; no tool call |
| `test_search_finds_a_tool_outside_the_shortlist` | query returns the hidden tool; no tool call |
| `test_search_result_carries_the_call_contract` | the result includes the input schema and fits `MAX_RESULT_SHOWN` |
| `test_search_refuses_when_the_flag_is_off` | `tool_search_enabled` check fails |
| `test_search_is_limited_to_two_per_turn` | third search refused |
| `test_search_never_returns_a_disallowed_tool` | `permissions.check_tool` filter |
| `test_scorers_rank_a_shared_fixture_identically` | gateway and agent weights cannot drift |
| `test_search_then_lookup_runs_the_read` | the hidden read executes, with arguments built from the search result alone |

Extend `services/agent/tests/unit/agent/test_reads.py`:

- the 10-or-fewer path is unchanged;
- with the flag off, every read is kept exactly as today;
- with the flag on, a read that falls outside the top 10 can be found through `find_tools` and is
  then allowed by `look_up`;
- a write returned by search is still refused by `look_up` (`tool_only_reads`).

### 8.7 Agent: planner and loop

Extend `services/agent/tests/unit/agent/test_planner.py`:

- with the flag off, the `<tools>` JSON is byte-identical to today (no `tool_search`, `domains`, or
  per-entry `domain` keys);
- with the flag on, it contains `tool_search: true`, the domains tuple, and each entry's `domain`;
- the system prompt bullet is present in the file and the rendered user prompt is unchanged
  otherwise;
- prompt framing tests still pass (the new bullet adds no placeholder).

Extend `services/agent/tests/unit/agent/test_loop.py`:

- `FindTools` parses and is refused when the flag is off;
- the second search passes; the third fails;
- a repeated search with the same query is refused by `not_done_before`.

### 8.8 Compatibility and regression

- `services/tools/tests/test_mcp_stdio.py` passes with only the additive domain assertion (already
  present since phase 2).
- `services/tools/tests/test_authorization_matrix.py` passes.
- `services/tools/tests/test_migrations.py` passes on fresh and upgraded schemas.
- `services/agent/tests/unit/adapters/test_tools_catalog.py` passes.
- `services/agent/tests/unit/test_config.py` passes, and
  `services/agent/tests/unit/test_docker_files.py` passes with `AGENT_TOOL_SEARCH` in the root
  `.env.example`.
- `services/agent/tests/fake_tools_mcp.py` still never starts the real tools service.
- `tool_generation_mcp/` is untouched; `git status` shows no files there.

### 8.9 Manual and end-to-end

After phase 5 (Code Mode is opt-in, so run this only when it is enabled):

```text
cd services/tools
python -m pytest -q tests/test_mcp_gateway_stdio.py tests/test_mcp_stdio.py
```

Start a manual server with a real database and a published tool:

```text
python -m tools_service.mcp_server --business-id <id> --identity <name> --database <db> --code-mode
```

Use the official MCP client to call `tools/list`, `search_tools`, `describe_tool`, and
`invoke_tool` for a read. Confirm the audit row has `channel="mcp_code_mode"` and the execution id
matches the envelope.

After phase 7, run an agent scenario with 11+ tools and a planner that searches, then looks up the
hidden tool. Confirm the trace has `find_tools` followed by `look_up`, and the reply is grounded
in the read result.

---

## 9. Migration and backfill

### 9.1 Order of operations

1. Ship the migration and the derivation code (phase 2, done). Existing rows are read correctly
   because derivation happens when `domain_id` is `NULL`.
2. Run the tests on a copy of the real database.
3. Optionally run the backfill (its CLI ships in phase 8):
   ```text
   python -m tools_service.domains --database data/tools.sqlite3 --apply
   ```
   It is optional: old rows derive correctly at read time without it.
4. Verify the distribution:
   ```sql
   SELECT domain_id, COUNT(*) FROM publications WHERE status='published' GROUP BY domain_id;
   ```
5. Only then scope a process with `--domain` (phase 4), and only when a client needs it. Code Mode
   (`--code-mode`, phase 5) is opt-in, read-only, and off unless the operator enables it.

### 9.2 Backfill safety

- The backfill is idempotent: it only updates rows with `domain_id IS NULL`.
- It never disables, republishes, or changes an artifact.
- It never touches a production connector or credential.
- If an artifact is missing or its spec was deleted, the row gets `general` and the report says
  `source=fallback`; the operator can republish or fix the label later.
- The backfill is a CLI, not a startup hook, so a read-only deployment never writes unexpectedly.
- A backfill write is indistinguishable from a normal publication write in the row itself, so there
  is no separate "undo the backfill" action; setting `domain_id` back to `NULL` is a manual restore
  and does not change tool behavior (read-time derivation takes over).

### 9.3 Area renames

If the owner reorganizes areas, existing publications keep their persisted `domain_id` until they
are republished. The backfill only fills `NULL` rows; it cannot relabel an existing one, so there is
no forced recompute. This is intentional: a published label should not change under a client's feet.
Section 14.1 records the alternative (always derive at read time) and why the persisted value wins.

---

## 10. Rollout and rollback

### 10.1 Rollout order

The plan uses **phases** (section 12) as the only numbering. This table maps the operational rollout
to those phases so an operator does not have to hold two sequences in their head.

| Rollout step | Plan phase | Gate |
|---|---|---|
| Docs only | 0, 1 | Done (`3a769be`) |
| Migration + derivation + metadata | 2 | Done (`3fe870a`, `fb8959c`); tools 774 passed, 1 pre-existing failure |
| Gateway extraction, no new flags | 3 | Done (`e502920`); same wire, full tools suite green except the pre-existing route-count drift |
| `--domain` | 4 | Done; opt-in and unused by the shipped agent, which keeps one process per `(business, identity)` |
| `--code-mode` | 5 | Done; opt-in (`--code-mode` / `TOOLS_MCP_CODE_MODE=1`), read-only, no write allowed; unused by the shipped agent |
| Agent domain metadata + ranking | 6 | Done (`c645f89`); `AGENT_TOOL_SEARCH=0` keeps the old menu; the same deployable unit as phase 7 |
| Agent `find_tools` + `FocusDomain` | 7 | Done (`1f7861c`); same deployable unit as phase 6; one tenant in staging; traces show find then lookup; eval unchanged |
| Backfill + dashboard badge + docs | 8 | Done (`504b5d6`); operator reviews the domain distribution; the `--domain` example landed with phase 4 |
| Deferred work | 9 | Not in this branch |
| Default changes | phase 2 only | Additive domain keys and the `domain_id` column; everything in phases 4-8 is flag-gated. Any other default change needs a new review |

### 10.2 What to watch

- `tools/list` count per `(business, identity, domain)`.
- Number of distinct `domain_id`s per business; a sudden `general` spike means derivation failed.
- `tool_not_published` rate after enabling `--domain`; a spike means a client asks for the wrong
  domain or a publication moved.
- gateway `search_tools` calls and agent `find_tools` moves: counts, result counts, and zero-result
  rate.
- `invoke_tool` calls, all read-only; `code_mode_read_only` count should be zero in normal use.
- Latency of `tools/list` and `search_tools`; both should stay proportional to the published set.
- Agent fallback rate, `agent_moves`, and `no_evidence_count` after enabling search.

### 10.3 Rollback

- **Domain metadata:** harmless additive keys. No rollback needed. A client that cannot tolerate
  unknown meta keys is already incompatible with the existing `_meta.tools` extension point.
- **`--domain`:** remove the flag. The process lists all domains again. No data migration.
- **`--code-mode`:** remove the flag / unset `TOOLS_MCP_CODE_MODE`. The meta-tools disappear; native
  calls are unchanged. No data migration.
- **Agent search:** set `AGENT_TOOL_SEARCH=0`. The shortlist and move set return to the exact old
  behavior because the ranking and the move are gated.
- **Migration:** the nullable `domain_id` column and the index are additive. Do not write a down
  migration; leave them in place. A rollback of the application still works with the column present.
- **Backfill:** it only fills `NULL`s. If a label is wrong, republish the artifact or correct the
  specification's areas; do not hand-edit the database unless the operator accepts the audit gap.

### 10.4 What must not be rolled back

- The publication re-check, identity binding, access enforcement, write gates, and production
  promotion checklist. These are not part of this change and must not be weakened to make the new
  path simpler.

---

## 11. Observability

Add log lines (structlog or the existing logger style) at these points:

| Event | Fields | Never log |
|---|---|---|
| `mcp_gateway_start` | business_id, identity, production, domain, code_mode | credentials, customer values |
| `mcp_gateway_list` | business_id, identity, domain, native_count, meta_count | tool arguments |
| `mcp_gateway_domain_empty` | domain, known domain count | publication contents |
| `mcp_code_mode_search` | query_length, domain, result_count, truncated | query text |
| `mcp_code_mode_describe` | tool name, found | schema values (they are not secret, but no need) |
| `mcp_code_mode_invoke` | tool name, read_only, status, execution_id | arguments, output |
| `mcp_code_mode_refused` | tool name, code (`code_mode_read_only`) | arguments |
| `publication_domain_missing` | publication id, business id, artifact id | artifact content |
| `publication_domain_stale` | publication id, stored domain, recomputed primary | artifact content |
| `publication_domain_merged` | merged slug, kept label, merged label | artifact content |

The existing execution audit already records `channel`, `publication_id`, `tool_name`, and the
execution id. Code Mode uses `channel="mcp_code_mode"` so the two paths are distinguishable in the
audit.

Ownership by phase, so no event is orphaned:

- phase 2: `publication_domain_missing`, `publication_domain_stale`, `publication_domain_merged`;
- phase 3: `mcp_gateway_start`, `mcp_gateway_list`;
- phase 4: `mcp_gateway_domain_empty` (it needs a domain to be requested);
- phase 5: `mcp_code_mode_search`, `mcp_code_mode_describe`, `mcp_code_mode_invoke`,
  `mcp_code_mode_refused`, and the `channel="mcp_code_mode"` audit value;
- phase 7: the agent side reuses `agent_steps`; no new event type.

Do not add a new metric endpoint in this plan. The logs and the existing execution rows are enough
to answer "is anyone using Code Mode?" and "did a domain filter hide a tool?".

---

## 12. Phases and commits

Each commit is small and green. Do not squash the phases; the history should show the migration, the
gateway, and the agent change separately.

### Phase 0 - Baseline (done)

- Ran the current tools and agent suites on the branch.
- Recorded the counts: tools `753 passed, 1 failed`; agent `4270 passed, 1 failed`.
  Both failures pre-date this work: the tools route-count drift in `test_target_system.py`
  (expects 23 routes, finds 25) and the old group-name wording test in the agent. They are recorded,
  not fixed.
- `git status` showed only the known untracked artifacts.
- No code change.

### Phase 1 - Concepts and plan (done)

- Committed the two documents and the review file: `docs(mcp): add domain separation concepts and
  plan` (`3a769be`).
- No runtime change.

### Phase 2 - Derive and persist publication domains (done)

Files: `domains.py` (new; derivation only, no CLI), `publication.py`, `publishing.py`,
`promotion.py`, `persistence/migrations/versions.py`, `test_migrations.py`, `test_domains.py`,
`test_publication_domains.py`, `test_mcp_stdio.py` (the existing listing test gains the new
`_meta.tools` assertion; no behavior change), `test_publication.py` and `test_production.py`
(additive assertions).

Commits: `feat(tools): derive and persist publication domains` (`3fe870a`), followed by
`fix(tools): keep the domain check off the artifact load path` (`fb8959c`) from the independent
review.

Exit criteria, all met:

- migration 11 applies to a fresh and an old database (`test_migrations.py`);
- new publications have `domain_id` on both the sandbox and the promotion insert paths;
- old publications derive a domain at read time (unit and read-path tests);
- `_meta.tools.domain` is on the wire;
- existing MCP tests pass with only the new assertion.

Evidence: tools `774 passed, 1 failed`; the failure is the phase-0 route-count drift. Agent suite
unchanged (this phase does not touch it).

### Phase 3 - Extract the in-process gateway (done)

Files: `mcp_gateway.py` (new), `mcp_server.py`, `tests/helpers/stdio.py` (the stdio fixture moved out
of `test_mcp_stdio.py`), `test_mcp_gateway.py` (unit), `test_mcp_gateway_stdio.py`.

Commit: `refactor(tools): extract the in-process MCP gateway` (`e502920`).

Exit criteria, all met:

- no behavior change without flags: the same native list, no meta-tools, the same `mcp_stdio`
  audit channel;
- `build_server` keeps its first four positional parameters and adds `domain` at the end;
- the real stdio test passes unchanged (only its fixture import moved);
- the gateway has no executor access: it calls `service.published_tools` and
  `service.invoke_published` only.

Evidence: `test_mcp_gateway.py` 3 passed; `test_mcp_gateway_stdio.py` + `test_mcp_stdio.py` 4 passed
(2 variants each); the rest of the tools suite `777 passed, 1 failed` in 8m39s, the failure being the
phase-0 route-count drift. `mcp_gateway_start` and `mcp_gateway_list` are logged;
`mcp_gateway_domain_empty` moves to phase 4, where a domain can actually be requested.

### Phase 4 - Add the `--domain` filter

Files: `mcp_server.py`, `publication.py`, `service.py`, gateway tests, the README/integration
notes, and the optional `services/agent/config/tools.domains.example.json`.

Commit: `feat(tools): add an optional domain filter to the MCP gateway`

Exit criteria, all met:

- list and call filter by domain (`test_a_domain_scope_narrows_the_list_and_the_call`,
  `test_the_domain_flag_scopes_the_list_and_the_call`);
- an out-of-domain call is `tool_not_published` with the scope in the message and sends no backend
  request (the same stdio test asserts the fixture request count);
- identity and publication checks are unchanged: the gateway still calls
  `published_tools`/`invoke_published` only, so the publication re-check, the fixed identity and the
  `mcp_stdio` audit channel are the phase-3 path with one extra filter argument;
- no domain, or a domain with no publications, is a valid empty state
  (`test_a_punctuation_only_domain_is_a_parser_error` pins only genuinely empty input as fatal; an
  unknown but well-formed domain lists nothing);
- `--domain` is CLI-only and unused by the shipped agent config, per §14.4.

Evidence: the focused gateway tests 9 passed, and the full tools suite ran `789 passed, 1 failed` in
9m27s, the failure being the pre-existing route-count drift.

### Phase 5 - Add opt-in read-only Code Mode

Files: `mcp_gateway.py`, `mcp_server.py`, `config.py`, `.env.example`,
`test_mcp_gateway_stdio.py`, `test_authorization_matrix.py`,
`Docs/reports/security_v5/authorization_matrix.md` (additive rows only; do not renumber existing
rows), `README.md`, `Docs/INTEGRATION.md`.

Commit: `feat(tools): add opt-in read-only Code Mode meta-tools`

Exit criteria, all met:

- meta-tools are absent by default (`test_meta_tools_are_absent_and_refused_unless_code_mode_is_on`,
  `test_code_mode_off_refuses_meta_tool_names`);
- search/describe/invoke work when enabled
  (`test_code_mode_lists_the_native_tools_then_the_meta_tools`,
  `test_search_and_describe_return_published_tools_without_executing`);
- invoke is read-only and refuses writes before any request
  (`test_invoke_refuses_a_write_before_any_execution`, `test_invoke_write_is_refused_without_a_request`,
  plus the fail-closed matrix in `test_invoke_fails_closed_when_the_annotation_and_the_artifact_disagree`);
- disabled publications disappear from search and invoke
  (`test_a_disabled_publication_disappears_from_search_and_invoke`);
- `channel="mcp_code_mode"` is in the audit
  (`test_invoke_read_runs_through_the_publication_and_records_its_channel`).

Evidence: the focused gateway tests 35 passed (unit) and 20 passed (stdio); the explicit
authorization rows MCP-11 to MCP-14 pass; the full tools suite ran `837 passed, 1 failed` in 13m21s,
the failure being the same pre-existing route-count drift in `test_target_system.py` (25 routes
detected, 23 expected). No agent code changed in this phase.

### Phase 6 - Carry domains and rank the agent shortlist

Files: `contracts/tools.py`, `adapters/tools_catalog.py`, `domain/agent.py`, `agent/reads.py`,
`turn/context.py`, `container.py`, `config.py`, `.env.example`, tests.

Commit: `feat(agent): carry tool domains and rank the shortlist`

Exit criteria, all met:

- `ToolSpec.domain` is populated from `_meta.tools.domain`; `ResolvedTool.domains` keeps the full
  tuple;
- `AGENT_TOOL_SEARCH=0` keeps the old shortlist exactly;
- `AGENT_TOOL_SEARCH=1` ranks deterministically and keeps intent/verify tools;
- `ToolMenuEntry.domain` is populated; the prompt change and its framing tests belong to phase 7.

Evidence: `test_tool_search.py` 10 passed; the catalog, contract, config and root-`.env.example`
tests 95 passed; the full agent suite `4283 passed, 1 failed` in 3m31s, the failure being the
phase-0 old group-name wording. `_old_shortlist` is today's body moved verbatim and a flag-off test on a
12-tool fixture asserts the exact list; the flag-on tests cover the cap, determinism, intent
overflow, the disallowed tool and the domain match. `domains_of` is built from the published list,
not the shortlist, so a domain whose tools were all cut is still visible; it is `()` when the flag
is off. mypy reports only the 22 errors that pre-date this phase (none in the changed files).

### Phase 7 - Add the agent find-tools move and the domain scope

Files: `domain/agent.py`, `agent/reads.py`, `agent/loop.py`, `agent/planner.py`,
`turn/context.py`, `prompts/planner_v1.md`, `tests/fake_tools_mcp.py`, `test_tool_search.py`,
`test_reads.py`, `test_planner.py`, `test_loop.py`.

Commit: `feat(agent): add an opt-in tool search fallback`

Exit criteria:

- a tool outside the shortlist is reachable through `find_tools` then lookup;
- `find_tools` is capped at two per turn;
- `find_tools` is refused when the flag is off;
- no write is enabled by `find_tools`;
- the trace shows the sequence;
- `AgentView.domains` lists every published domain, including one whose tools were all cut;
- `FocusDomain` narrows the next menu to that domain; a domain not in `domains` is refused with the
  available ones named; the focus is per turn, not per session;
- `FocusDomain` in the same commit as `find_tools`, both behind `AGENT_TOOL_SEARCH`.

Evidence: `test_tool_search.py` 23 passed; the targeted planner/reads/loop suite 125 passed; the
full agent suite `4307 passed, 1 failed` in 3m34s, the failure being the same pre-existing wording
check as phase 6.
mypy reports the same 22 errors as the phase-6 baseline, none in the changed files. The flag-off
`<tools>` JSON is pinned byte-identical and `SCHEMA_HINT` is pinned unchanged. `find_tools` is capped
at two per turn, refused when the flag is off, returns no disallowed tool, and its worst-case result
fits `MAX_RESULT_SHOWN`; a write it returns is still refused by `look_up`. A hidden read found
through search runs end to end, and the trace shows `find_tools`, `look_up`, `reply`. `FocusDomain`
refuses a domain that is not in the view's `domains` and names the available ones; the focus is
per turn and never stored on the session. The scorer fixture pins the documented weights (exact 100,
prefix 60, name 15, title 8, description 2, capability/domain 5). Phase 5's gateway scorer is
additive and independent of the agent's; its own tests pin the Code Mode ranking and paging.

### Phase 8 - Backfill, dashboard badge, docs

Files: the CLI entry point added to `domains.py` (the derivation module itself lands in phase 2),
`api/artifacts.py`, the artifact/business-tools page, README/integration docs, and (only if phase 4
shipped) `tools.domains.example.json` showing `--domain`. Phase 4 had not shipped here, so this commit
left the example out; phase 4 adds it later.

Commit: `chore(tools): backfill publication domains and document the rollout`

Exit criteria:

- the CLI reports and applies safely;
- the API accepts `?domain=`;
- the dashboard/badge is additive;
- the docs show one recommended config and the rollback flags;
- full suites green.

Evidence: `504b5d6`. The CLI defaults to a dry run and prints the derived `domain`, `label` and
`source` for each row; `--apply` updates only `domain_id IS NULL`, a second run reports "No
publications without a domain.", and `--business-id` limits the report. A missing or unreadable
artifact reports `general` with `source=fallback` instead of stopping the run. The CLI constructs
`Settings`/`Store` like `mcp_server.main`, so `Store.__init__` may still migrate the schema; the
backfill itself writes no publication row without `--apply`. `GET /api/v1/publications` accepts
`domain=` as a name or slug (`Bookings` and `bookings` match) and an unknown domain returns an empty
list; the unfiltered call is unchanged. The artifact page and the business tools page show the
label as an additive badge; the business table gains a Domain column and shows a dash until a tool
is published. README and `Docs/INTEGRATION.md` record the derivation, the API filter, the backfill
commands, the distribution SQL and the rollback flags. There is no `--domain` example in this commit
because phase 4 had not shipped; phase 4 adds the flag and the example after it.
`tests/test_domains.py` 18 passed and `tests/test_publication_domains.py`
9 passed; the full tools suite ran `786 passed, 1 failed` in 9m15s, the failure being the
pre-existing route-count drift in `tests/test_target_system.py` (25 vs 23).

### Phase 9 - Deferred work (not in this branch)

Write down, but do not implement:

- one process per domain (option B);
- HTTP transport with mutual authentication (option C);
- read-only composition: letting a client chain two read calls and return a combined result. It is
  a new execution path and needs the same audit and argument checks as a native call;
- write-enabled Code Mode with a client-side gate order;
- Vault/secret-store integration;
- per-domain policy or quotas.

---

## 13. Acceptance criteria

The active deliverable (phases 2, 3, 4, 5, 6, 7, 8) is complete when all of the following are true:

1. `python -m tools_service.mcp_server --business-id <id> --identity <name>` returns the same tool
   names, the same calls, the same errors and the same audit channel as at `c1fb4d5`. The one allowed
   difference is additive: `_meta.tools` gains the four domain keys (§10.3). Pin the baseline with a
   frozen expected list in the test, not with a prose claim.
2. `services/agent/config/tools.example.json` loads unchanged and every existing agent integration
   test passes.
3. Every new publication has a non-empty `domain_id`; every old publication derives one at read
   time; the backfill is idempotent.
4. `_meta.tools` carries `domain`, `domain_label`, `domain_source`, and `domains`.
5. With `AGENT_TOOL_SEARCH=0`, the agent's shortlist, menu, and move set are exactly the old ones
   for an 11+ tool tenant (the test asserts the exact old list, not a size).
6. With `AGENT_TOOL_SEARCH=1` on a fixture with at least 11 allowed tools, the menu is exactly 10
   unless intent/verify tools alone overflow it, a read outside it is returned by `find_tools` with
   its input schema, and a `LookUp` built from that result passes every existing check and reads.
7. The tools service, agent, migration, stdio, authorization, and prompt-framing suites are green.
8. `tool_generation_mcp/` is untouched; the repository-root `redteam_*.json` / `scan.json`,
   `Docs/reports/george_weekly/`, and the delivered V4/V5 ZIPs and reports are untouched and not
   committed.
9. No new network listener, child process, arbitrary code execution, or write path exists.
10. The docs state clearly that a domain is a label, not an authorization boundary.

Acceptance evidence (2026-12-02, head `ef31af8`):

1. `test_mcp_gateway_stdio.py` pins the exact native list, one call and the `mcp_stdio` audit
   channel; with the flag unset it also pins that no meta-tools are listed, and `_meta.tools` only
   gains the four domain keys.
2. `tests/unit/adapters/test_tools_catalog.py` loads `services/agent/config/tools.example.json`
   unchanged, and the full agent suite passes.
3. `test_publish_persists_domain_id` asserts a new publication's non-empty `domain_id`; a NULL row
   still derives at read time, and the backfill is idempotent in both the recording-store and CLI
   tests.
4. `test_publication_domains.py` asserts `domain`, `domain_label`, `domain_source` and `domains` on
   the publication view and on `_meta.tools`.
5-6. `test_tool_search.py` asserts the exact flag-off shortlist and menu, the ten-tool cap, intent
   overflow, determinism, domain preference, `find_tools` returning a hidden read with its schema,
   and `FocusDomain` refusing an unknown domain.
7. Tools `786 passed, 1 failed` (the phase-0 route-count drift) and agent `4307 passed, 1 failed`
   (the pre-existing group-name wording in a V5 report). Both predate the branch.
8. `git status` shows only the known untracked artifacts; `c1fb4d5..HEAD` has no change under
   `tool_generation_mcp/`.
9. The gateway and the CLI stay inside the existing process: no listener, child process, arbitrary
   code execution, or publication write path was added.
10. The concepts glossary, `services/tools/README.md` and `Docs/INTEGRATION.md` call a domain a
    discovery label, not an authorization boundary.

Acceptance evidence for phase 4 (2026-12-02):

11. Done. `test_the_domain_flag_scopes_the_list_and_the_call` starts the real stdio server with
    `--domain <published>` and asserts the list is exactly that publication's tool and a call
    succeeds; a process scoped to another domain lists nothing and its call returns
    `tool_not_published` without a fixture request. The fixture publishes one tool rather than 30
    across 3 domains; the multi-domain filter and the scoped refusal are asserted directly in
    `test_published_tools_carry_domain_and_filter_by_it` and
    `test_invoke_published_refuses_outside_domain`.

Acceptance evidence for phase 5 (2026-12-02):

12. Done. `--code-mode` lists the native tools plus exactly three meta-tools; `search_tools` and
    `describe_tool` are read-only; `invoke_tool` refuses writes before any request and routes reads
    through `invoke_published`, recording `channel="mcp_code_mode"`. A forged `annotations` or
    `_meta` in the request changes nothing; a native `tool_not_published` is an `MCPError` while a
    meta-tool one is a rejected envelope. The additive authorization rows MCP-11 to MCP-14 cover the
    Code Mode no-escalation, publication-state, list-scope and write-refusal checks. The full tools
    suite at this head ran `837 passed, 1 failed` in 13m21s, the failure being the pre-existing
    route-count drift; the agent suite is unchanged from phase 7 (`4307 passed, 1 failed`).

---

## 14. Decisions that need an answer

Each item is a real fork. The plan and the phases are written against the **proposed** default, so
the plan is executable as written; an answer that changes a default changes the named phase, not the
whole plan. Before the owning phase starts, its decision is recorded here as `Decided: <answer>`, and
a phase whose decision is still unanswered **must not start** with its default silently in place.

Status of each item: 14.2 and 14.6 were **decided 2026-12-01** by phase 2 as proposed; 14.1 and
14.9 were **decided 2026-12-01** as proposed and 14.9 was updated by the phase-5 direction; 14.5 was
**decided 2026-12-02** by phase 8 as proposed; 14.4 was **decided 2026-12-02** by phase 4 as
proposed; 14.3 was **decided 2026-12-02** by phase 5 as proposed (read-only, no write path); 14.7 is
**decided** (Fork 2, out of scope); 14.8 is **decided** (no model-backed specialists in this plan).

### 14.1 Primary domain vs all domains (phase 2) - DECIDED

**Decided 2026-12-01:** persist one primary `domain_id`; compute `domains` (all touched) at read
time; list a multi-domain tool in each domain for discovery.

- **Alternative:** persist a JSON list and make `domain_id` the first element.
- **Why:** the requirement names `domain_id` (singular), and the primary is stable. The computed list
  gives discovery without a second column.
- **Known consequence, accepted:** membership is recomputed from the artifact, so an area rename can
  change which `--domain` values select an existing publication even though `domain_id` does not
  change. Label stability and membership stability are different properties. If an owner needs both,
  switch to the alternative and store the list.

### 14.2 Saved area names vs raw tags (phase 2) - DECIDED

**Decided 2026-12-01:** use the saved `spec_areas` area name when it exists; otherwise use the API's
own tag/path label; otherwise `general`. `domain_source` reports `areas` only when every resolved
name came from the saved row, otherwise `tags` as soon as any step fell back.

- **Alternative:** always use the raw tag, even when the owner named the area.
- **Why the default:** the owner's area name is the language the dashboard already shows. The raw
  tag is the fallback, not the primary. Phase 2 implements this in `domains.for_content`.

### 14.3 Writes through `invoke_tool` (phase 5) - DECIDED

**Decided 2026-12-02:** never in this plan. `invoke_tool` is read-only for the lifetime of this plan:
it requires `read_only_hint=true` and an artifact whose every step is `GET`/`HEAD`/`OPTIONS` with
`effect=read`, and it refuses anything else with `code_mode_read_only` before a request. Phase 5
implements this and adds no write flag.

- **Alternative:** a flag that allows writes for a trusted client.
- **Why the default:** a direct write bypasses the agent's confirmation, policy, ownership, and
  result-verification gates. A flag would make that bypass one environment variable away. If it is
  ever needed, it needs its own client-side gate design and review.

### 14.4 A dedicated `--domain` process (phase 4) - DECIDED

**Decided 2026-12-02:** support the flag for operators and tests, but do not use it in the shipped
agent config. The agent keeps one process per `(business, identity)`. Phase 4 implements the flag;
`services/agent/config/tools.example.json` is unchanged.

- **Alternative:** add a per-tenant `domain` field to `ToolsConfig` and start one process per
  domain.
- **Why the default:** the latter is option B's fan-out in disguise and multiplies processes without
  a requirement.

### 14.5 Dashboard domain filter (phase 8) - DECIDED

**Decided 2026-12-02:** add `?domain=` to the publications API and an additive badge on the artifact
and business tools pages; no separate domains route. Phase 8 implements this (`504b5d6`).

- **Alternative:** add it in phase 2 with the migration.
- **Why the default:** the first migration should be small and testable on its own. The UI is not on
  the safety path.

### 14.6 Domain slug collisions (phase 2) - DECIDED

**Decided 2026-12-01:** merge names that slug to the same ID; keep the first step-order label; log
`publication_domain_merged`.

- **Alternative:** append `-2`, `-3`.
- **Why the default:** a merged domain is easier to explain than a hidden duplicate. The event lets
  the owner rename an area if the merge is wrong. Phase 2 implements this in `domains.slug`/pairing.

### 14.7 Knowledge as an MCP domain (decided, not an open question)

- **Decision:** keep knowledge behind the agent's `EvidenceProvider`; do not expose it as an MCP
  tool domain. This was decided in Fork 2 of the concepts document, not deferred to this list.
- **Alternative:** expose knowledge as a fourth domain with retrieval tools.
- **Why:** knowledge is a retrieval/citation path with its own evidence rules. Moving it into MCP
  would duplicate those rules or weaken them. Revisit only if knowledge becomes executable.

### 14.8 Domain specialist sub-agents (decided, not planned)

- **Proposed:** no separate model per domain. The planner stays singular; the domain only narrows
  the menu (`FocusDomain`, section 5.9) when `AGENT_TOOL_SEARCH` is on. A model-backed specialist
  (Fork 6's G2) is deferred until measurement shows the single planner picks the wrong domain or
  the wrong tool with a domain-scoped menu.
- **Alternative:** an orchestrator model plus one read-only specialist per domain, each seeing only
  its own tools and returning a proposed call or a summary for the orchestrator to emit.
- **Why the default:** an extra model call per delegated step competes with a 5-move, 20-second
  turn budget, adds a second prompt to evaluate, and adds a second place the trace must explain.
  None of that is justified without a measured failure. A specialist that *runs* tools is rejected
  outright: it would create a second place that must enforce identity, confirmation, and audit,
  against rule 1 ("the LLM proposes, code decides").

### 14.9 Ship Code Mode now or as a follow-up (phases 4-5) - DECIDED

**Decided 2026-12-01:** ship Code Mode last and client-gated. Phases 2, 3, 6, 7, 8 are the
deliverable; phases 4 and 5 (the `--domain` filter and the meta-tools) land only when a real client
needs them, in their own commits. Nothing is removed from this plan: the design and its tests stay
here so the work is ready, and `--domain` may still ship early because it is small and read-only.

**Update 2026-12-02:** `--domain` (phase 4) shipped early under that allowance; it is opt-in and the
agent config does not use it. Code Mode (phase 5) was then directed for implementation, and it ships
opt-in and read-only under §14.3: off unless `--code-mode` or `TOOLS_MCP_CODE_MODE=1` is set, with no
write path and no change to the shipped agent config.

- **Alternative:** build it now as planned, so the surface is ready.
- **Why:** the plan itself says the agent will not enable `--code-mode` and that the intended
  consumer does not exist yet. That makes three meta-tools, their schemas, their authorization rows,
  and their tests speculative work on a security-sensitive surface. Landing it later costs nothing;
  landing it now costs review attention that phases 2-3 need.

---

## 15. Appendix: worked examples

### 15.1 Deriving a domain

Specification `spec_1` has operations tagged `orders` and `customers`. The owner saved areas:

```json
{
  "areas": [
    {"id": "a1", "name": "Orders", "group_keys": ["orders"]},
    {"id": "a2", "name": "Customers", "group_keys": ["customers"]}
  ]
}
```

Artifact `art_1` has steps `s1` on `GET /orders/{id}` and `s2` on `POST /tickets`. The ticket
operation is tagged `support`, which no saved area mentions. Derivation:

- `s1` -> group `orders` -> area `Orders` -> slug `orders`, source `areas`.
- `s2` -> group `support` -> no saved area -> label `Support` -> slug `support`, source `tags`.
- `domain_id = "orders"`, `domain_label = "Orders"`, `domains = ("orders", "support")`,
  `domain_source = "tags"` (tool-wide: one step fell back to a tag, so the whole derivation is
  `tags`).
- `--domain orders` lists it; `--domain support` lists it too because `domains` contains `support`.
- `--domain billing` does not list it.

### 15.2 `_meta.tools` on the wire

```json
{
  "publication_id": "pub_123",
  "artifact_id": "art_123",
  "artifact_sha256": "…",
  "proposal_id": "prop_123",
  "proposal_version": 2,
  "environment": "sandbox",
  "execution_enabled": true,
  "production_ready": false,
  "activated": false,
  "domain": "orders",
  "domain_label": "Orders",
  "domain_source": "areas",
  "domains": ["orders", "support"]
}
```

### 15.3 Code Mode search result

Request:

```json
{"query": "where is my order", "limit": 5}
```

Response:

```json
{
  "status": "succeeded",
  "output": {
    "tools": [
      {
        "name": "get_order_v2_ab12cd34",
        "title": "Get order",
        "domain": "orders",
        "kind": "read",
        "description": "Read one order the caller owns.",
        "score": 26
      }
    ],
    "total": 1,
    "truncated": false
  },
  "error": null,
  "message": null,
  "execution_id": null,
  "writes": [],
  "tool": "search_tools",
  "publication_id": null,
  "artifact": null,
  "environment": null,
  "production_ready": false
}
```

`score` is the sum of the weights in §4.4 (name token 15, title token 8, description token 2, read
tool 1). The number is illustrative of the ranking, not a contract; tests assert order, not values.

### 15.4 Code Mode write refusal

Request:

```json
{"name": "create_ticket_v1_9f8e7d6c", "arguments": {"order_id": "ORD-1", "reason": "late"}}
```

Response (abridged):

```json
{
  "status": "rejected",
  "output": null,
  "error": {
    "code": "code_mode_read_only",
    "category": "permission_denied",
    "message": "invoke_tool runs read tools only; no request was sent"
  },
  "message": "This tool changes data; use a native call or the agent's action gates.",
  "execution_id": null,
  "writes": [],
  "tool": "invoke_tool"
}
```

No backend request is made.

### 15.5 Agent trace shape

With `AGENT_TOOL_SEARCH=1`, a planner that needs a tool outside the shortlist:

```json
{
  "agent_steps": [
    {
      "move": {"kind": "find_tools", "query": "return status", "why": "the refund tool is not listed"},
      "checks": [{"name": "tool_search_enabled", "passed": true}],
      "result": "{\"tools\":[{\"name\":\"get_return_status_v1_...\",\"kind\":\"read\",\"domain\":\"returns\"}],\"total\":1,\"truncated\":false}"
    },
    {
      "move": {"kind": "look_up", "tool": "get_return_status_v1_...", "arguments": {"order_id": "ORD-1"}},
      "checks": [{"name": "tool_is_published", "passed": true}],
      "result": "{\"returns\":[...]}"
    }
  ]
}
```

The normal `look_up` checks still run; search is not a bypass.

---

## 16. Phase evidence template

Copy this block into the phase's commit message or the tracking note:

```text
Phase: <number and name>
Commands:
  - <command> -> <count> passed
  - <command> -> <count> passed
Behavior:
  - <what changed, in one or two lines>
Compatibility:
  - <which existing suites ran unchanged>
Deviations:
  - <none, or the decision and why>
```
