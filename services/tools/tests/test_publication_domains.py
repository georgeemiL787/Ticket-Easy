"""Publication domains: persisted on both insert paths, exposed in the view and in _meta.tools.

The desk fixture is in-process (mock transport), so these assert the publication boundary itself, not
the MCP transport. The stdio test keeps owning the wire assertions.
"""
import pytest

from tools_service import publishing
from tools_service.config import AppError
from helpers.desk import arguments, generated, review_and_build
from helpers.publication import publish, with_evidence


@pytest.fixture
def published(desk):
    """One published sandbox desk tool: the smallest state every test below needs."""
    pid = generated(desk)
    artifact = review_and_build(desk, pid)
    with_evidence(desk, artifact["id"])
    record = publish(desk, artifact["id"]).json()
    assert record["status"] == "published", record
    return desk, artifact, record


def test_publish_persists_domain_id(published):
    d, artifact, record = published
    assert (record["domain"], record["domain_label"], record["domain_source"]) == ("bookings", "Bookings", "tags")
    assert record["domains"] == ["bookings", "requests"]
    row = d.service.store.one("SELECT domain_id FROM publications WHERE id=?", (record["id"],))
    assert row["domain_id"] == "bookings"


def test_a_disabled_publication_still_reports_its_domain(published):
    d, artifact, record = published
    d.client.post(f'/api/v1/publications/{record["id"]}/disable', json=dict(note="test withdrawal"))
    view = d.service.publication(record["id"])
    assert view["status"] == "disabled" and view["domain"] == "bookings" and view["domains"] == ["bookings", "requests"]


def test_published_tools_carry_domain_and_filter_by_it(published):
    d, artifact, record = published
    name = publishing.tool_name(artifact["id"], artifact["content"])
    [tool] = d.service.published_tools(d.bid, "alice")
    assert tool["meta"]["tools"]["domain"] == "bookings"
    assert tool["meta"]["tools"]["domain_label"] == "Bookings"
    assert tool["meta"]["tools"]["domain_source"] == "tags"
    assert tool["meta"]["tools"]["domains"] == ["bookings", "requests"]
    assert d.service.published_tools(d.bid, "alice", domain="Bookings")[0]["name"] == name
    assert d.service.published_tools(d.bid, "alice", domain="requests")[0]["name"] == name
    assert d.service.published_tools(d.bid, "alice", domain="refunds") == []


def test_invoke_published_refuses_outside_domain(published):
    d, artifact, record = published
    name = publishing.tool_name(artifact["id"], artifact["content"])
    before = d.state()["requests"]
    with pytest.raises(AppError) as exc:
        d.service.invoke_published(d.bid, "alice", name, arguments(d), domain="refunds")
    assert exc.value.code == "tool_not_published" and "refunds" in exc.value.message
    assert len(d.state()["requests"]) == len(before)


def test_an_old_row_without_a_domain_derives_on_the_read_path(published):
    """A publication written before migration 11 has domain_id NULL; the view derives it, and lists filter on it."""
    d, artifact, record = published
    with d.service.store.connect(write=True) as c:
        c.execute("UPDATE publications SET domain_id=NULL WHERE id=?", (record["id"],))
    view = d.service.publication(record["id"])
    assert (view["domain"], view["domain_label"], view["domain_source"], view["domains"]) == ("bookings", "Bookings", "tags", ["bookings", "requests"])
    assert [p["id"] for p in d.service.publications(d.bid, domain="bookings")] == [record["id"]]
    assert d.service.publications(d.bid, domain="refunds") == []


def test_a_missing_artifact_with_no_stored_domain_refuses_the_call(published, monkeypatch):
    """The domain check must answer 'not published in this domain', not surface an artifact error."""
    d, artifact, record = published
    name = publishing.tool_name(artifact["id"], artifact["content"])
    with d.service.store.connect(write=True) as c:
        c.execute("UPDATE publications SET domain_id=NULL WHERE id=?", (record["id"],))

    def missing(aid):
        raise AppError("artifact_missing", "The artifact is gone", 404)

    monkeypatch.setattr(d.service.building, "artifact", missing)
    before = d.state()["requests"]
    with pytest.raises(AppError) as exc:
        d.service.invoke_published(d.bid, "alice", name, arguments(d), domain="bookings")
    assert exc.value.code == "tool_not_published" and "bookings" in exc.value.message
    assert len(d.state()["requests"]) == len(before)


def test_the_publications_api_filters_by_domain(published):
    d, artifact, record = published
    listed = d.client.get("/api/v1/publications", params=dict(business_id=d.bid, domain="Bookings")).json()
    assert [p["id"] for p in listed] == [record["id"]]
    assert d.client.get("/api/v1/publications", params=dict(business_id=d.bid, domain="refunds")).json() == []
    assert len(d.client.get("/api/v1/publications", params=dict(business_id=d.bid)).json()) == 1


def test_the_artifact_and_business_pages_show_the_domain_badge(published):
    d, artifact, record = published
    badge = f'title="{record["domain"]}">{record["domain_label"]}</span>'
    assert badge in d.client.get(f'/artifacts/{artifact["id"]}').text
    business = d.client.get(f"/businesses/{d.bid}").text
    assert "<th>Domain</th>" in business and badge in business


def test_publishing_tool_merges_domain_meta(published):
    d, artifact, record = published
    row = d.service.store.one("SELECT * FROM publications WHERE id=?", (record["id"],))
    tool = publishing.tool(row, artifact["content"], domain=dict(domain="orders", label="Orders", source="areas", all=["orders", "customers"]))
    meta = tool["meta"]["tools"]
    assert (meta["domain"], meta["domain_label"], meta["domain_source"], meta["domains"]) == ("orders", "Orders", "areas", ["orders", "customers"])
    # Every existing key is still there, and the call-side annotation is unchanged.
    assert meta["publication_id"] == record["id"] and meta["artifact_sha256"] == artifact["sha256"]
    assert tool["annotations"]["read_only_hint"] is False
