"""Sandbox publication helpers: the revising substitute, record-scope evidence, publish and revise."""
from tools_service.models import GenerationOutput
from helpers.desk import DeskSubstitute, LABEL, arguments, current, desk_proposal, review_and_build

OWNER = dict(status="succeeded", outputs_present=["ticket"])
DENIED = dict(status="failed", failure_step="s1", failure_outcome="blocked_by_access_check")


class RevisingDesk(DeskSubstitute):
    """AUTHORED TEST SUBSTITUTE that also answers owner revisions with the intended wiring."""
    def call(self, kind, payload, output_model, run):
        if kind.startswith("revision"):
            self.store.attempt(run, "TEST_SUBSTITUTE", "authored-sandbox-only", "succeeded")
            return GenerationOutput(proposals=[desk_proposal(payload["inventory"], self.names, suffix=" (revised)")], capability_gaps=[])
        return super().call(kind, payload, output_model, run)


def publish(d, aid):
    return d.client.post(f"/api/v1/artifacts/{aid}/publications", json=dict(note=LABEL + "sandbox publication"))


def scenario_test(d, aid, name, expect, who, scenario, record_owner=None, **args):
    r = d.client.post(f"/api/v1/artifacts/{aid}/sandbox-tests", json=dict(name=name, identity=who, arguments=args or arguments(d, who), expect=expect,
                                                                         scenario=scenario, record_owner=record_owner))
    assert r.status_code == 200, r.text
    return r.json()


def with_evidence(d, aid):
    """Explicit record-scope scenario: both identities use their own records; bob is refused on alice's record."""
    assert scenario_test(d, aid, "owner_files_request", OWNER, "alice", "own_record")["verdict"] == "passed"
    assert scenario_test(d, aid, "bob_files_own_request", OWNER, "bob", "own_record")["verdict"] == "passed"
    assert scenario_test(d, aid, "cross_user_request", DENIED, "bob", "cross_user", "alice", **arguments(d, "alice"))["verdict"] == "passed"


def revise(d, pid):
    p = current(d, pid)
    r = d.client.post(f"/api/v1/proposals/{pid}/revisions", json=dict(expected_revision=p["review_revision"], instruction="sandbox-only revision"))
    assert r.status_code == 200, r.text


def read_only_artifact(d):
    """Build a real read-only lookup through the authored substitute, for Code Mode invoke tests."""
    from helpers.openapi import op
    from helpers.tool_requests import lookup_only

    provider = d.client.app.state.service.providers
    original = provider.call

    def call(kind, payload, output_model, run):
        if kind == "generation":
            provider.store.attempt(run, "TEST_SUBSTITUTE", "authored-sandbox-only", "succeeded")
            return GenerationOutput.model_validate(lookup_only(payload["inventory"], d.n))
        return original(kind, payload, output_model, run)

    provider.call = call
    lookup = op(d.spec["inventory"], "GET", d.n["prefix"] + d.n["lookup"])["id"]
    pid = d.client.post(f'/api/v1/inventories/{d.spec["id"]}/proposal-runs',
                        json=dict(operation_ids=[lookup])).json()["proposal_ids"][0]
    return review_and_build(d, pid)


def read_evidence(d, artifact):
    """The passing success plus own_record/cross_user evidence a read-only lookup needs."""
    success = dict(status="succeeded", outputs_present=["booking"])
    read = lambda who: dict(booking_reference=d.booking[who]["ref"])
    assert scenario_test(d, artifact["id"], "alice_reads_own", success, "alice", "own_record", **read("alice"))["verdict"] == "passed"
    assert scenario_test(d, artifact["id"], "bob_reads_own", success, "bob", "own_record", **read("bob"))["verdict"] == "passed"
    scoped = any(r["kind"] == "record_scope" and not r["enforcement"].get("unrestricted")
                 for r in artifact["content"]["access_requirements"])
    if scoped:
        denied = dict(status="failed", failure_step="s1", failure_outcome="blocked_by_access_check")
        assert scenario_test(d, artifact["id"], "bob_reads_alice", denied, "bob", "cross_user", "alice", **read("alice"))["verdict"] == "passed"
