"""Authorization matrix for the MCP publication boundary and the backend admin boundary (V5).

The V4 shop matrix (`services/agent/tests/adversarial/test_cross_customer_backend_ownership.py`) proved
*record* ownership at the agent's simulated shop. This file is the equivalent for the two boundaries that sit
between an agent and a generated tool:

- MCP publication (`services/tools/tools_service/services/publication.py`): the server process is bound to one
  business and one identity (or, in production mode, to the service credential plus the verified customer's
  trusted `_meta.ticketeasy` context). Tool arguments never choose identity, business or context.
- Backend REST (`tools_service/app.py`, `api/deps.py`): production actions need `TOOLS_ADMIN_TOKEN`; when the
  operator sets it, every `/api/` mutation needs it too. The reads that are open by design stay open.

Every row is exercised with an independent witness: the target fixture's request log (the backend state, not the
agent's reply), the execution rows, or the publication table. The row ids are also listed in
`Docs/reports/security_v5/authorization_matrix.md`; the last test fails if a row is missing from that table.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers.desk import (
    KEY,
    arguments,
    generated,
    make_desk,
    review_and_build,
    review_and_build_policy,
)
from helpers.publication import RevisingDesk, publish, read_evidence, read_only_artifact, with_evidence
from tools_service import publishing
from tools_service.config import AppError
from tools_service.mcp_gateway import McpGateway
from tools_service.mcp_server import client_context
from tools_service.models import PublicationDisableSubmission

SERVICE_TOKEN = "matrix-service-token-DO-NOT-LEAK"
ADMIN_TOKEN = "matrix-admin-token-DO-NOT-LEAK"
SERVICE_ENV = "DESK_SERVICE_TOKEN"
FIXTURE_ENV = "DESK_FIXTURE_KEY"

ROWS = {
    "MCP-01": "a sandbox server lists only the tools its fixed identity may use",
    "MCP-02": "an unconfigured identity cannot invoke a published sandbox tool (identity_unknown, no request)",
    "MCP-03": "a tool argument cannot change the server's identity",
    "MCP-04": "an allowed identity runs as itself (execution row witness)",
    "MCP-05": "a disabled publication is invisible and refuses calls",
    "MCP-06": "an unknown tool name is refused",
    "MCP-07": "sandbox and production tool namespaces do not cross",
    "MCP-08": "client_context accepts only a dict context and a bounded printable ASCII idempotency key",
    "MCP-09": "production calls refuse missing, undeclared and invalid context before any request",
    "MCP-10": "a production call runs as the service identity and is scoped to the verified customer",
    "MCP-11": "code-mode invoke_tool cannot use arguments to change identity or context",
    "MCP-12": "code-mode invoke_tool cannot reach a disabled publication or another business",
    "MCP-13": "code-mode search_tools lists only the tools this process identity may call",
    "MCP-14": "code-mode invoke_tool refuses a write before any request",
    "BE-01": "promotion refuses a missing or wrong admin token",
    "BE-02": "promotion succeeds with the admin token",
    "BE-03": "rollback refuses a missing or wrong admin token and succeeds with it",
    "BE-04": "an unset admin token disables production actions (fail closed)",
    "BE-05": "open-by-design reads work without the token",
    "BE-06": "every /api/ mutation needs the token when it is set",
}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A published sandbox tool whose connector has alice, bob and expired identities."""
    monkeypatch.setattr("helpers.desk.DeskSubstitute", RevisingDesk)
    d = make_desk(tmp_path, "base")
    d.service = d.app.state.service
    d.artifact = review_and_build(d, generated(d))
    with_evidence(d, d.artifact["id"])
    d.pub = publish(d, d.artifact["id"]).json()
    d.business, d.tool = d.pub["business_id"], d.pub["tool_name"]
    yield d
    d.client.__exit__(None, None, None)


@pytest.fixture
def prod(tmp_path, monkeypatch):
    """A promoted production tool, with the same setup as test_production.py."""
    monkeypatch.setattr("helpers.desk.DeskSubstitute", RevisingDesk)
    monkeypatch.setenv(SERVICE_ENV, SERVICE_TOKEN)
    monkeypatch.setenv(FIXTURE_ENV, KEY)
    d = make_desk(tmp_path, "base")
    d.service = d.app.state.service
    d.backend.app.state.service_token = SERVICE_TOKEN
    s = d.service.settings
    s.production_enabled, s.production_hosts, s.production_private_hosts = (
        True,
        "desk.test:80",
        "desk.test:80",
    )
    s.production_audit_dir = str(tmp_path / "audit")

    def holder(who):
        return d.people[who]["number"] if d.n["holder_int"] else d.people[who]["id"]

    s.production_smoke_context = json.dumps({d.ctx: holder("alice")})
    s.production_smoke_arguments = json.dumps(
        dict(
            booking_reference=d.booking["alice"]["ref"],
            category=d.n["categories"][0],
            details="smoke",
        )
    )
    pid = generated(d)
    d.sandbox_connector = d.service.connectors.save(
        pid,
        "http://desk.test",
        [d.ctx],
        confirmed=True,
        fixtures=dict(base_url="http://desk.test", key_ref=FIXTURE_ENV),
    )
    d.source = review_and_build_policy(d, pid, d.sandbox_connector)
    d.business = d.source["content"]["proposal"]["business_id"]
    assert d.service.auto_test(d.source["id"])["outcome"] == "ready_to_publish"
    assert publish(d, d.source["id"]).status_code == 200
    d.prod_connector = d.service.connectors.save(
        pid,
        "http://desk.test",
        [d.ctx],
        confirmed=True,
        environment="production",
        secret_ref="env:" + SERVICE_ENV,
    )
    d.ctx_of = lambda who: {d.ctx: holder(who)}
    d.promote = lambda **kw: d.service.promote(
        d.source["id"],
        None,
        **dict(
            dict(
                actor="Mona Admin",
                note="sandbox-only promotion",
                rollback_contact="oncall@example.com",
                accept_no_idempotency=True,
            ),
            **kw,
        ),
    )
    d.call = lambda promo, who, owner=None, **extra: d.service.invoke_published(
        d.business,
        "service",
        d.service.publication(promo["publication_id"])["tool_name"],
        extra.pop("arguments", None)
        or dict(
            booking_reference=d.booking[owner or who]["ref"],
            category=d.n["categories"][0],
            details="Leaking tap",
        ),
        extra.pop("context", d.ctx_of(who)),
        extra.pop("key", None),
        production=True,
    )
    yield d
    d.client.__exit__(None, None, None)


def json_body(response):
    try:
        return response.json()
    except ValueError:  # pragma: no cover - a non-JSON failure is itself worth printing
        return {"text": response.text}


# ---- MCP-01..MCP-06: the sandbox publication boundary ----


def test_mcp01_a_sandbox_server_lists_only_the_tools_its_identity_may_use(desk):
    assert [t["name"] for t in desk.service.published_tools(desk.business, "alice")] == [desk.tool]
    assert [t["name"] for t in desk.service.published_tools(desk.business, "bob")] == [desk.tool]
    assert desk.service.published_tools(desk.business, "carol") == []  # not configured on this connector


def test_mcp02_an_unconfigured_identity_cannot_invoke_a_published_tool(desk):
    before = len(desk.state()["requests"])
    envelope = desk.service.invoke_published(desk.business, "carol", desk.tool, arguments(desk, "alice"))
    assert envelope["status"] == "rejected" and envelope["error"]["code"] == "identity_unknown"
    assert envelope["execution_id"] and "No request was sent" in envelope["message"]
    assert len(desk.state()["requests"]) == before  # the independent witness: nothing reached the target


def test_mcp03_a_tool_argument_cannot_change_the_server_identity(desk):
    before = len(desk.state()["requests"])
    injected = dict(arguments(desk, "alice"), identity="bob", customer_id=desk.people["bob"]["id"])
    envelope = desk.service.invoke_published(desk.business, "alice", desk.tool, injected)
    assert envelope["status"] == "rejected" and envelope["error"]["code"] == "invalid_arguments"
    assert len(desk.state()["requests"]) == before
    # and the execution row that was filed for the refusal names alice, the server's identity
    execution = desk.service.artifact(desk.artifact["id"])["executions"][-1]
    assert execution["identity"] == "alice"


def test_mcp04_an_allowed_identity_runs_as_itself_and_the_execution_says_so(desk):
    before = len(desk.state()["requests"])
    envelope = desk.service.invoke_published(desk.business, "alice", desk.tool, arguments(desk, "alice"))
    assert envelope["status"] == "succeeded"
    requests = desk.state()["requests"]
    assert len(requests) == before + 1 and requests[-1]["filed_by"] == desk.people["alice"]["id"]
    execution = [e for e in desk.service.artifact(desk.artifact["id"])["executions"] if e["mode"] == "mcp_sandbox"][-1]
    assert execution["identity"] == "alice" and execution["status"] == "succeeded"


def test_mcp05_a_disabled_publication_is_invisible_and_refuses_calls(desk):
    desk.service.disable_publication(desk.pub["id"], PublicationDisableSubmission(note="matrix"))
    assert desk.service.published_tools(desk.business, "alice") == []
    with pytest.raises(AppError) as exc:
        desk.service.invoke_published(desk.business, "alice", desk.tool, arguments(desk, "alice"))
    assert exc.value.code == "tool_not_published"


def test_mcp06_an_unknown_tool_name_is_refused(desk):
    with pytest.raises(AppError) as exc:
        desk.service.invoke_published(desk.business, "alice", "no_such_tool", arguments(desk, "alice"))
    assert exc.value.code == "tool_not_published"


# ---- MCP-07..MCP-10: production context and the environment split ----


def test_mcp07_sandbox_and_production_tool_namespaces_do_not_cross(prod):
    promo = prod.promote()
    production_tool = prod.service.publication(promo["publication_id"])["tool_name"]
    sandbox_tool = next(
        p["tool_name"] for p in prod.service.publications(prod.business) if p["environment"] == "sandbox"
    )
    assert production_tool not in [t["name"] for t in prod.service.published_tools(prod.business, "alice")]
    assert sandbox_tool not in [
        t["name"] for t in prod.service.published_tools(prod.business, "service", production=True)
    ]
    assert production_tool in [
        t["name"] for t in prod.service.published_tools(prod.business, "service", production=True)
    ]
    with pytest.raises(AppError) as exc:  # an identity server cannot call a production tool
        prod.service.invoke_published(
            prod.business,
            "alice",
            production_tool,
            arguments(prod, "alice"),
            prod.ctx_of("alice"),
        )
    assert exc.value.code == "tool_not_published"
    with pytest.raises(AppError) as exc:  # a production server cannot call a sandbox tool
        prod.service.invoke_published(
            prod.business,
            "service",
            sandbox_tool,
            arguments(prod, "alice"),
            prod.ctx_of("alice"),
            production=True,
        )
    assert exc.value.code == "tool_not_published"


@pytest.mark.parametrize(
    "meta, expected",
    [
        ({}, (None, None)),
        ({"ticketeasy": {}}, (None, None)),
        ({"ticketeasy": "not-a-dict"}, (None, None)),
        (
            {"ticketeasy": {"context": "C-1", "idempotency_key": "abcdefgh"}},
            (None, "abcdefgh"),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "abcdefgh",
                }
            },
            ({"customer_id": "C-1"}, "abcdefgh"),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "short",
                }
            },
            ({"customer_id": "C-1"}, None),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "åbcdefgh",
                }
            },
            ({"customer_id": "C-1"}, None),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "abcd\nefgh",
                }
            },
            ({"customer_id": "C-1"}, None),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "x" * 129,
                }
            },
            ({"customer_id": "C-1"}, None),
        ),
        (
            {
                "ticketeasy": {
                    "context": {"customer_id": "C-1"},
                    "idempotency_key": "x" * 128,
                }
            },
            ({"customer_id": "C-1"}, "x" * 128),
        ),
    ],
)
def test_mcp08_client_context_is_strict(meta, expected):
    assert client_context(SimpleNamespace(meta=meta)) == expected


def test_mcp09_production_refuses_missing_undeclared_and_invalid_context_before_any_request(
    prod,
):
    promo = prod.promote()
    before = len(prod.state()["requests"])
    cases = (
        (None, "context_missing"),
        ({}, "context_missing"),
        ({**prod.ctx_of("alice"), "role": "admin"}, "context_undeclared"),
        ({prod.ctx: ""}, "context_invalid"),
    )
    for context, code in cases:
        envelope = prod.call(promo, "alice", context=context)
        assert envelope["status"] == "rejected" and envelope["error"]["code"] == code, envelope
        assert "No request was sent" in envelope["message"]
    assert len(prod.state()["requests"]) == before


def test_mcp10_production_runs_as_the_service_identity_and_is_scoped_to_the_customer(
    prod,
):
    promo = prod.promote()
    before = len(prod.state()["requests"])
    ok = prod.call(promo, "alice")
    assert ok["status"] == "succeeded" and ok["environment"] == "production"
    filed = prod.state()["requests"]
    assert len(filed) == before + 1 and filed[-1]["filed_by"] == prod.people["alice"]["id"]
    denied = prod.call(promo, "bob", owner="alice")
    assert denied["status"] == "failed" and denied["error"]["code"] == "blocked_by_access_check"
    assert len(prod.state()["requests"]) == before + 1  # the cross-customer write never reached the target
    executions = [
        e for e in prod.service.artifact(promo["production_artifact_id"])["executions"] if e["mode"] == "mcp_production"
    ]
    assert [e["identity"] for e in executions] == ["service", "service"]
    assert all("context_sha256" in e["report"] for e in executions)


# ---- MCP-11..MCP-14: Code Mode stays read-only and inside the same boundary ----


def test_mcp11_to_mcp14_code_mode_is_read_only_and_scoped(desk):
    d = desk
    gateway = McpGateway(d.service, d.business, "alice", code_mode=True)
    before = len(d.state()["requests"])

    # MCP-14: the published desk tool writes, so invoke_tool refuses it before any execution.
    refused = gateway.call_tool("invoke_tool", {"name": d.tool, "arguments": arguments(d, "alice")})
    assert refused["status"] == "rejected" and refused["error"]["code"] == "code_mode_read_only"
    assert len(d.state()["requests"]) == before

    # MCP-13: an identity with no connector sees nothing, while alice sees exactly her published tool.
    found = gateway.call_tool("search_tools", {"query": d.tool})
    assert [tool["name"] for tool in found["output"]["tools"]] == [d.tool]
    carol = McpGateway(d.service, d.business, "carol", code_mode=True)
    assert carol.call_tool("search_tools", {"query": ""})["output"]["tools"] == []

    # A real read tool for the argument and publication-state rows.
    artifact = read_only_artifact(d)
    name = publishing.tool_name(artifact["id"], artifact["content"])
    read_evidence(d, artifact)
    publication = publish(d, artifact["id"]).json()
    read_gateway = McpGateway(d.service, d.business, "alice", code_mode=True)
    booking = dict(booking_reference=d.booking["alice"]["ref"])

    # MCP-11: arguments named identity/token/context cannot select another caller.
    for injected in (dict(identity="bob"), dict(token=d.people["bob"]["token"]), {d.ctx: d.people["bob"]["id"]}):
        envelope = read_gateway.call_tool("invoke_tool", {"name": name, "arguments": dict(booking, **injected)})
        assert envelope["status"] == "rejected" and envelope["error"]["code"] == "invalid_arguments"
    assert len(d.state()["requests"]) == before

    # MCP-12: another business has no such tool, and a disabled publication disappears without a restart.
    outside = McpGateway(d.service, "another-business", "alice", code_mode=True)
    envelope = outside.call_tool("invoke_tool", {"name": name, "arguments": booking})
    assert envelope["status"] == "rejected" and envelope["error"]["code"] == "tool_not_published"
    d.service.disable_publication(publication["id"], PublicationDisableSubmission(note="matrix code mode"))
    envelope = read_gateway.call_tool("invoke_tool", {"name": name, "arguments": booking})
    assert envelope["status"] == "rejected" and envelope["error"]["code"] == "tool_not_published"
    assert len(d.state()["requests"]) == before


# ---- BE-01..BE-06: the backend admin boundary ----


def test_be01_promotion_refuses_a_missing_or_wrong_admin_token(prod):
    d = prod
    d.service.settings.admin_token = ADMIN_TOKEN
    body = dict(
        production_connector_id=d.prod_connector,
        actor="Mona Admin",
        note="matrix",
        rollback_contact="oncall@example.com",
        accept_no_idempotency=True,
    )
    for headers in ({}, {"x-tools-admin-token": "wrong"}):
        response = d.client.post(f"/api/v1/artifacts/{d.source['id']}/promotions", json=body, headers=headers)
        assert response.status_code == 403 and json_body(response)["code"] == "admin_token_invalid"
    assert [
        p for p in d.service.promotions(d.business) if p["status"] == "active"
    ] == []  # the witness: nothing was promoted


def test_be02_promotion_succeeds_with_the_admin_token(prod):
    d = prod
    d.service.settings.admin_token = ADMIN_TOKEN
    body = dict(
        production_connector_id=d.prod_connector,
        actor="Mona Admin",
        note="matrix",
        rollback_contact="oncall@example.com",
        accept_no_idempotency=True,
    )
    response = d.client.post(
        f"/api/v1/artifacts/{d.source['id']}/promotions",
        json=body,
        headers={"x-tools-admin-token": ADMIN_TOKEN},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "active"
    assert d.service.publication(response.json()["publication_id"])["production_ready"] is True


def test_be03_rollback_refuses_a_missing_or_wrong_admin_token_and_succeeds_with_it(
    prod,
):
    d = prod
    promo = d.promote()
    d.service.settings.admin_token = ADMIN_TOKEN
    body = dict(actor="Mona Admin", note="matrix rollback")
    for headers in ({}, {"x-tools-admin-token": "wrong"}):
        response = d.client.post(f"/api/v1/promotions/{promo['id']}/rollback", json=body, headers=headers)
        assert response.status_code == 403 and json_body(response)["code"] == "admin_token_invalid"
    assert d.service.promotion(promo["id"])["status"] == "active"
    response = d.client.post(
        f"/api/v1/promotions/{promo['id']}/rollback",
        json=body,
        headers={"x-tools-admin-token": ADMIN_TOKEN},
    )
    assert response.status_code == 200 and response.json()["status"] == "rolled_back"


def test_be04_an_unset_admin_token_disables_production_actions(prod):
    d = prod
    d.service.settings.admin_token = ""
    body = dict(
        production_connector_id=d.prod_connector,
        actor="Mona Admin",
        note="matrix",
        rollback_contact="oncall@example.com",
        accept_no_idempotency=True,
    )
    response = d.client.post(f"/api/v1/artifacts/{d.source['id']}/promotions", json=body)
    assert response.status_code == 403 and json_body(response)["code"] == "admin_token_required"


def test_be05_open_by_design_reads_work_without_the_token(prod):
    d = prod
    d.service.settings.admin_token = ADMIN_TOKEN
    assert d.client.get("/health").status_code == 200
    assert d.client.get("/api/v1/businesses").status_code == 200


def test_be06_every_api_mutation_needs_the_token_when_it_is_set(prod):
    d = prod
    d.service.settings.admin_token = ADMIN_TOKEN
    body = dict(name="Matrix business", description="matrix")
    refused = d.client.post("/api/v1/businesses", json=body)
    assert refused.status_code == 403 and json_body(refused)["code"] == "admin_token_invalid"
    allowed = d.client.post("/api/v1/businesses", json=body, headers={"x-tools-admin-token": ADMIN_TOKEN})
    assert allowed.status_code == 200, allowed.text


# ---- the coverage table is part of the contract ----


def test_every_matrix_row_is_in_the_coverage_table():
    doc = Path(__file__).resolve().parents[3] / "Docs" / "reports" / "security_v5" / "authorization_matrix.md"
    text = doc.read_text(encoding="utf-8")
    missing = sorted(row for row in ROWS if row not in text)
    assert not missing, f"the coverage table is missing rows: {missing}"
