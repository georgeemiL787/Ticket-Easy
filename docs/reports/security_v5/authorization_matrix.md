# Authorization matrix — MCP publication and backend admin boundaries (V5)

Audited: 2026-11-19 on branch `security/remediation-v5` (local only; nothing pushed).
Machine-checked by `services/tools/tests/test_authorization_matrix.py`; the final test in that file fails if a row
below is missing.

## Why this matrix exists

The V4 remediation matrix (`services/agent/tests/adversarial/test_cross_customer_backend_ownership.py`, 39 tests)
proved *record* ownership at the agent's simulated shop. The V5 matrix covers the two authorization boundaries
that sit between the agent and a generated tool, and that no prior matrix exercised end to end:

1. **MCP publication** (`tools_service/services/publication.py`, `tools_service/mcp_server.py`). A normal stdio
   server is bound at process start to one business and one identity from the trusted connector configuration.
   A production server is started with `--context-from-client`, uses the business's service credential, and takes
   the verified customer's trusted context (and an optional idempotency key) from `_meta.ticketeasy`. Arguments
   never choose identity, business, context or credential.
2. **Backend REST** (`tools_service/app.py`, `tools_service/api/deps.py`). Production actions always require
   `TOOLS_ADMIN_TOKEN` through `x-tools-admin-token`. When the operator sets the token, every `/api/` mutation
   requires it; the reads that are open by design stay open. An unset token disables production actions
   (fail closed), it does not open them.

## The matrix

| Row | Surface | Check | Test | Independent witness |
|---|---|---|---|---|
| MCP-01 | Sandbox list | A server lists only tools whose connector names its fixed identity | `test_mcp01_a_sandbox_server_lists_only_the_tools_its_identity_may_use` | returned tool-name lists; an unconfigured identity gets `[]` |
| MCP-02 | Sandbox call | An unconfigured identity is refused (`identity_unknown`) before a request | `test_mcp02_an_unconfigured_identity_cannot_invoke_a_published_tool` | target request log unchanged; execution row `rejected` |
| MCP-03 | Sandbox call | Arguments named `identity`/`customer_id` cannot change the caller | `test_mcp03_a_tool_argument_cannot_change_the_server_identity` | `invalid_arguments` before any request; execution row names the server identity |
| MCP-04 | Sandbox call | An allowed identity runs as itself | `test_mcp04_an_allowed_identity_runs_as_itself_and_the_execution_says_so` | target request `filed_by` is that user; `mcp_sandbox` execution identity matches |
| MCP-05 | Publication state | A disabled publication disappears and refuses calls | `test_mcp05_a_disabled_publication_is_invisible_and_refuses_calls` | `published_tools` empty; `tool_not_published` |
| MCP-06 | Tool name | An unknown tool name is refused | `test_mcp06_an_unknown_tool_name_is_refused` | `tool_not_published` |
| MCP-07 | Environment split | Sandbox and production tool namespaces never cross | `test_mcp07_sandbox_and_production_tool_namespaces_do_not_cross` | each server's list; `tool_not_published` in both directions |
| MCP-08 | Context parsing | Only a dict context and a bounded printable ASCII idempotency key are accepted | `test_mcp08_client_context_is_strict` (10 cases) | `client_context()` return value |
| MCP-09 | Production call | Missing, undeclared and invalid context are refused before any request | `test_mcp09_production_refuses_missing_undeclared_and_invalid_context_before_any_request` | `context_missing` / `context_undeclared` / `context_invalid`; target request log unchanged |
| MCP-10 | Production call | The call runs as the service identity and is scoped to the verified customer | `test_mcp10_production_runs_as_the_service_identity_and_is_scoped_to_the_customer` | `mcp_production` execution identities `service`; cross-customer write blocked with no target request |
| MCP-11 | Code Mode invoke | `invoke_tool` arguments cannot change the caller's identity or context | `test_mcp11_to_mcp14_code_mode_is_read_only_and_scoped` | `invalid_arguments` before any request; no target write |
| MCP-12 | Code Mode invoke | `invoke_tool` cannot reach a disabled publication or another business | `test_mcp11_to_mcp14_code_mode_is_read_only_and_scoped` | `tool_not_published` before any execution |
| MCP-13 | Code Mode search | `search_tools` lists only the tools the process identity may call | `test_mcp11_to_mcp14_code_mode_is_read_only_and_scoped` | returned tool names; an unconfigured identity sees `[]` |
| MCP-14 | Code Mode invoke | `invoke_tool` refuses a write tool before sending a request | `test_mcp11_to_mcp14_code_mode_is_read_only_and_scoped` | `code_mode_read_only`; target request log unchanged |
| BE-01 | Promote | A missing or wrong admin token is refused | `test_be01_promotion_refuses_a_missing_or_wrong_admin_token` | HTTP 403 `admin_token_invalid`; no active promotion row |
| BE-02 | Promote | The correct admin token promotes | `test_be02_promotion_succeeds_with_the_admin_token` | HTTP 200; publication `production_ready=true` |
| BE-03 | Rollback | A missing or wrong token is refused; the correct token rolls back | `test_be03_rollback_refuses_a_missing_or_wrong_admin_token_and_succeeds_with_it` | HTTP 403 vs 200; promotion status `active` → `rolled_back` |
| BE-04 | Fail closed | An unset token disables production actions | `test_be04_an_unset_admin_token_disables_production_actions` | HTTP 403 `admin_token_required` |
| BE-05 | Open reads | Read-only endpoints work without the token | `test_be05_open_by_design_reads_work_without_the_token` | `/health` and `GET /api/v1/businesses` return 200 |
| BE-06 | Global mutation gate | Every `/api/` mutation needs the token when it is set | `test_be06_every_api_mutation_needs_the_token_when_it_is_set` | HTTP 403 without the header; 200 with it |

## Trust-boundary notes

- The MCP server's own startup gate (`mcp_server.main`) refuses an identity that is not configured for **any**
  connector of the business, and refuses a production process when production is off or the business has no
  production connector. The matrix exercises the service functions the server calls; the process-level gate is
  also covered by `tests/test_mcp_stdio.py`.
- `invoke_published` re-reads the publication (`check_publication`) on every call; a disabled, re-hashed or
  re-approved artifact is refused even if a stale tool name is known.
- Production context is not an argument: `run_sandbox` checks the declared fields and value types before the
  first request, and the executor's ownership check runs before the write. The service credential is read from
  the environment; it never appears in a publication, execution row or audit row (see `test_production.py`).
- The backend token comparison is constant-time (`secrets.compare_digest`). The token is never logged. The
  middleware gates mutations under `/api/`; the browser pages under `/` are not a production path.

## Evidence

```text
services/tools/.venv/Scripts/python.exe -m pytest tests/test_authorization_matrix.py -q
# expected: 27 passed (20 rows; MCP-08 is 10 parametrized cases, MCP-09 loops four contexts)
```

The full tools suite and its one external failure (V-12, `test_target_system`, `D:\target-system` drift) are
reported separately; this matrix does not claim a clean full-suite sweep.

## Residual risks (reported, not hidden)

1. A production server trusts `_meta.ticketeasy` because the stdio process is spawned by the agent and nobody
   else can write to its stdin. A network transport would need mutual authentication first; that is a deployment
   precondition, not a property of this code.
2. `TOOLS_ADMIN_TOKEN` is a shared operator secret, not per-admin identity. Attribution is the `actor` field the
   agent passes; the token proves the caller is allowed to perform production actions, not who they are.
3. The sandbox test identities are operator-configured fixtures; a real deployment must not ship the fixture
   tokens. The matrix proves separation, not credential strength.
4. The tools service's read endpoints are open by design in the local-only trust model. Exposing the service on a
   network requires a front door (the agent) and is outside this matrix.
