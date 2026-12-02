"""Domain derivation: slugs, saved areas versus tags, multi-domain tools, collisions, and backfill.

The derivation is pure enough to test against a real Store with a tiny specification and area row;
the backfill's write path uses a recording store so it can assert exactly what would be written.
"""
import json
import sqlite3
from contextlib import contextmanager

import pytest

from tools_service import domains
from tools_service.persistence import Store
from tools_service.persistence.util import dump

INVENTORY = dict(
    operations=[
        dict(id="o1", method="GET", path="/orders/{id}", tags=["orders"]),
        dict(id="o2", method="GET", path="/customers", tags=["customers"]),
    ],
    evidence=[],
)


def content(*operation_ids, spec_id=None):
    artifact = dict(steps=[dict(operation_id=o) for o in operation_ids])
    if spec_id:
        artifact["source"] = dict(spec_id=spec_id)
    return artifact


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "domains.db"))
    with s.connect(write=True) as c:
        c.execute("INSERT INTO businesses VALUES('b1','Shop','A shop','2025-01-01')")
        c.execute("INSERT INTO specifications VALUES('s1','b1','api.json','abc',X'7B7D',NULL,?,'2025-01-01')", (dump(INVENTORY),))
    return s


def add_areas(store, *areas, selected=None):
    with store.connect(write=True) as c:
        c.execute("INSERT INTO spec_areas(spec_id,content,source,selected,created_at) VALUES('s1',?,'ai',?,'2025-01-01')",
                  (dump(dict(areas=list(areas), error=None)), dump(list(selected)) if selected else None))


def test_slug_is_stable_bounded_and_ascii():
    assert domains.slug("Order management") == "order-management"
    assert domains.slug("  Orders!! ") == "orders"
    assert domains.slug("orders___customers") == "orders-customers"
    assert domains.slug("x" * 200) == "x" * domains.MAX_DOMAIN_ID
    assert not domains.slug("x" * 63 + " y").endswith("-")
    assert domains.slug("طلبات") == ""
    assert domains.slug(None) == ""


def test_saved_area_name_wins_over_tag(store):
    add_areas(store, dict(id="a1", name="Order management", group_keys=["orders"]))
    info = domains.for_content(store, content("o1", spec_id="s1"))
    assert (info.primary, info.label, info.source, info.all) == ("order-management", "Order management", "areas", ("order-management",))


def test_tag_fallback_uses_api_groups(store):
    info = domains.for_content(store, content("o1", spec_id="s1"))
    assert (info.primary, info.label, info.source) == ("orders", "Orders", "tags")


def test_missing_spec_is_general(store):
    info = domains.for_content(store, content("o1"))
    assert (info.primary, info.label, info.source, info.all) == ("general", "General", "fallback", ("general",))
    assert domains.for_content(store, {}) == domains.fallback()


def test_multi_area_tool_has_primary_and_all_in_step_order(store):
    add_areas(store, dict(id="a1", name="Orders", group_keys=["orders"]), dict(id="a2", name="Customers", group_keys=["customers"]))
    info = domains.for_content(store, content("o2", "o1", "o1", spec_id="s1"))
    assert info.primary == "customers" and info.all == ("customers", "orders")


def test_only_selected_areas_name_a_tool(store):
    add_areas(store, dict(id="a1", name="Orders", group_keys=["orders"]), dict(id="a2", name="Customers", group_keys=["customers"]),
              selected=["a1"])
    # The customers step is outside the owner's selection: it falls back to the API's own tag.
    info = domains.for_content(store, content("o1", "o2", spec_id="s1"))
    assert info.all == ("orders", "customers") and info.source == "tags"


def test_slug_collision_merges_without_losing_the_label(store, caplog):
    add_areas(store, dict(id="a1", name="Orders", group_keys=["orders"]),
              dict(id="a2", name="orders!", group_keys=["customers"]))
    info = domains.for_content(store, content("o1", "o2", spec_id="s1"))
    assert info.all == ("orders",) and info.label == "Orders"
    assert any(r.getMessage().startswith("publication_domain_merged") for r in caplog.records)


def test_an_arabic_only_label_keeps_its_text_and_a_general_id(store):
    add_areas(store, dict(id="a1", name="طلبات", group_keys=["orders"]))
    info = domains.for_content(store, content("o1", spec_id="s1"))
    assert (info.primary, info.label, info.source) == ("general", "طلبات", "fallback")


def test_pairing_skips_a_label_without_an_ascii_slug(store):
    add_areas(store, dict(id="a1", name="طلبات", group_keys=["orders"]), dict(id="a2", name="Customers", group_keys=["customers"]))
    info = domains.for_content(store, content("o1", "o2", spec_id="s1"))
    assert (info.primary, info.label, info.all) == ("customers", "Customers", ("customers",))


def test_matches_slugs_its_input():
    info = domains.DomainInfo("order-management", "Order management", ("order-management", "customers"), "areas")
    assert info.matches("Order Management") and info.matches("customers")
    assert not info.matches("") and not info.matches("refunds")


def test_for_publication_prefers_the_stored_value(store):
    add_areas(store, dict(id="a1", name="Order management", group_keys=["orders"]))
    row = dict(id="pub1", artifact_id="a1", domain_id="legacy")
    info = domains.for_publication(store, None, row, content=content("o1", spec_id="s1"))
    assert (info.primary, info.source, info.all[0]) == ("legacy", "areas", "legacy")
    assert info.all == ("legacy", "order-management")


def test_for_publication_without_content_uses_the_stored_slug(store):
    row = dict(id="pub1", artifact_id="gone", domain_id="order-management")
    info = domains.for_publication(store, None, row)
    assert (info.primary, info.label, info.source, info.all) == ("order-management", "Order Management", "stored", ("order-management",))


def test_a_corrupt_artifact_does_not_break_the_read_path(store):
    class Broken:
        def artifact(self, aid):
            raise ValueError("corrupt artifact json")

    info = domains.for_publication(store, Broken(), dict(id="pub1", artifact_id="a1", domain_id=None))
    assert info == domains.fallback()


def test_the_missing_event_names_the_publication_only(caplog):
    domains.log_missing("pub1", "b1", "a1")
    [record] = [r for r in caplog.records if r.getMessage().startswith("publication_domain_missing")]
    assert record.getMessage() == "publication_domain_missing publication_id=pub1 business_id=b1 artifact_id=a1"


class RecordingStore:
    """A store that records the backfill's writes while reading specifications from a real store."""

    def __init__(self, rows, real=None):
        self.rows, self.real, self.updates = rows, real, []

    def all(self, sql, args=()):
        return [dict(r) for r in self.rows] if "FROM publications" in sql else self.real.all(sql, args)

    def one(self, sql, args=()):
        return self.real.one(sql, args)

    @contextmanager
    def connect(self, write=False):
        yield self

    def execute(self, sql, args):
        self.updates.append((sql, args))
        return type("Cursor", (), {"rowcount": 1})()


def test_backfill_only_touches_null_rows(store):
    add_areas(store, dict(id="a1", name="Order management", group_keys=["orders"]))
    rows = [dict(id="pub1", artifact_id="a1", tool_name="t1", domain_id=None)]
    building = type("Building", (), {"artifact": lambda self, aid: dict(content=content("o1", spec_id="s1"))})()
    dry = RecordingStore(rows, store)
    report = domains.backfill(dry, building, apply=False)
    assert report == [dict(id="pub1", tool_name="t1", domain="order-management", label="Order management",
                           source="areas", applied=False)]
    assert dry.updates == []
    live = RecordingStore(rows, store)
    report = domains.backfill(live, building, business_id="b1", apply=True)
    assert report[0]["applied"] is True
    [(sql, args)] = live.updates
    assert "domain_id IS NULL" in sql and args == ("order-management", "pub1")


def test_backfill_reports_fallback_for_a_missing_artifact(store):
    rows = [dict(id="pub1", artifact_id="gone", tool_name="t1", domain_id=None)]
    report = domains.backfill(RecordingStore(rows, store), domains._ArtifactContent(store))
    assert report[0]["domain"] == "general" and report[0]["source"] == "fallback"


def seed_cli_database(path):
    """A database shaped like a real one, small enough to write directly."""
    store = Store(str(path))
    with store.connect(write=True) as c:
        c.execute("INSERT INTO businesses VALUES('b1','Shop','A shop','2025-01-01')")
        c.execute("INSERT INTO specifications VALUES('s1','b1','api.json','abc',X'7B7D',NULL,?,'2025-01-01')",
                  (dump(INVENTORY),))
    artifact = content("o1", spec_id="s1")
    conn = sqlite3.connect(str(path))  # the artifact/proposal chain is irrelevant here, so foreign keys stay off
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("INSERT INTO artifacts(id,proposal_id,version,decision_id,sha256,content,created_at) "
                 "VALUES('a1','p1',1,'d1','sha',?,'2025-01-01')", (dump(artifact),))
    conn.execute("INSERT INTO publications(id,artifact_id,proposal_id,version,business_id,artifact_sha256,decision_id,"
                 "evidence,environment,tool_name,note,publisher,published_at,status) "
                 "VALUES('pub1','a1','p1',1,'b1','sha','d1','{}','sandbox','t1','n','o','2025-01-01','published')")
    conn.commit()
    conn.close()
    return store


def test_the_cli_reports_and_writes_only_when_asked(tmp_path, capsys):
    store = seed_cli_database(tmp_path / "cli.db")
    assert domains.main(["--database", str(tmp_path / "cli.db")]) == 0
    assert "dry run" in capsys.readouterr().out
    assert store.one("SELECT domain_id FROM publications WHERE id='pub1'")["domain_id"] is None

    assert domains.main(["--database", str(tmp_path / "cli.db"), "--apply"]) == 0
    output = capsys.readouterr().out
    assert "applied" in output and "source=tags" in output
    assert store.one("SELECT domain_id FROM publications WHERE id='pub1'")["domain_id"] == "orders"

    assert domains.main(["--database", str(tmp_path / "cli.db"), "--apply"]) == 0
    assert "No publications without a domain." in capsys.readouterr().out


def test_the_cli_can_be_limited_to_one_business(tmp_path, capsys):
    seed_cli_database(tmp_path / "cli.db")
    assert domains.main(["--database", str(tmp_path / "cli.db"), "--business-id", "another"]) == 0
    assert "No publications without a domain." in capsys.readouterr().out
