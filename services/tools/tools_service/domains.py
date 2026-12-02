"""Publication domains: derive, compare and backfill the area a published tool belongs to.

A domain is a label for discovery, never an authorization boundary. It is derived from the API
document's own tags/paths (through `areas.py`) or from the areas the owner saved, and persisted as
`domain_id` on the publication. No MCP, no HTTP, no executor, and no credentials live here.

Deriving at read time keeps old publications working: a row with `domain_id IS NULL` is labelled from
its artifact's steps, the specification's inventory and its saved areas. A read path never writes.
"""
import json
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass

from . import areas as business_areas
from .config import AppError, Settings
from .persistence.db import Store

log = logging.getLogger("tools_service.domains")

FALLBACK_DOMAIN = "general"
FALLBACK_LABEL = "General"
MAX_DOMAIN_ID = 64


@dataclass(frozen=True)
class DomainInfo:
    """What one published tool is called, where it sits, and how that was learned."""
    primary: str          # slug, e.g. "order-management"
    label: str            # human label, e.g. "Order management"
    all: tuple[str, ...]  # every domain the tool touches, primary first
    source: str           # "areas" | "tags" | "fallback" | "stored"

    def matches(self, wanted):
        """True when `wanted` names any of this tool's domains; comparison is on the slug."""
        slugged = slug(wanted) if isinstance(wanted, str) else ""
        return bool(slugged) and slugged in self.all

    def meta(self):
        """The internal shape `publishing.tool` consumes. Not the wire object (see the plan §4.1)."""
        return dict(domain=self.primary, label=self.label, source=self.source, all=list(self.all))


def slug(text):
    """A stable ASCII identifier for a human label, or "" when nothing survives.

    The label itself keeps its Unicode; only the identifier is normalized. An Arabic-only label
    therefore falls back to `general` instead of producing an empty, unstable ID.
    """
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return cleaned[:MAX_DOMAIN_ID].strip("-")


def title_of(value):
    return (value or FALLBACK_DOMAIN).replace("-", " ").replace("_", " ").strip().title()


def fallback():
    return DomainInfo(FALLBACK_DOMAIN, FALLBACK_LABEL, (FALLBACK_DOMAIN,), "fallback")


def log_missing(publication_id, business_id, artifact_id):
    """The operator signal for a publication that could not be labelled; never the artifact content."""
    log.warning("publication_domain_missing publication_id=%s business_id=%s artifact_id=%s", publication_id, business_id, artifact_id)


def _spec_id(store, content, spec_id):
    """The specification behind an artifact: the argument, its own source record, or the version row."""
    if spec_id:
        return spec_id
    source = content.get("source") or {}
    if isinstance(source, dict) and source.get("spec_id"):
        return source["spec_id"]
    proposal = content.get("proposal") or {}
    if proposal.get("id") and proposal.get("version") is not None:
        try:
            row = store.one("SELECT spec_id FROM versions WHERE proposal_id=? AND version=?", (proposal["id"], proposal["version"]))
        except AppError:
            return None
        return row["spec_id"]
    return None


def _area_map(store, spec_id):
    """{group_key: area name} from the owner's saved areas, or {} when there are none.

    A non-empty selection restricts the map to the selected areas, so a domain follows what the owner
    actually published from. `included_ids` is recomputed by `discovery.areas`; here only the stored
    `group_keys` are needed.
    """
    rows = store.all("SELECT content,selected FROM spec_areas WHERE spec_id=?", (spec_id,))
    if not rows:
        return {}
    row = rows[0]
    try:
        content = json.loads(row["content"])
        selected = json.loads(row["selected"]) if row["selected"] else None
    except (TypeError, ValueError):
        return {}
    chosen = set(selected) if selected else None
    mapping = {}
    for area in content.get("areas") or []:
        if chosen is not None and area.get("id") not in chosen:
            continue
        name = (area.get("name") or "").strip()
        if not name:
            continue
        for key in area.get("group_keys") or []:
            mapping.setdefault(key, name)
    return mapping


def _memo_entry(store, content, spec_id, memo):
    proposal = content.get("proposal") or {}
    key = (proposal.get("id"), proposal.get("version")) if proposal.get("id") else None
    if memo is not None and key in memo:
        return memo[key]
    resolved = _spec_id(store, content, spec_id)
    inventory, area_map = None, {}
    if resolved:
        try:
            inventory = json.loads(store.one("SELECT inventory FROM specifications WHERE id=?", (resolved,))["inventory"])
        except AppError:
            inventory = None
        if inventory is not None:
            area_map = _area_map(store, resolved)
    entry = dict(spec_id=resolved, inventory=inventory, area_map=area_map)
    if memo is not None and key is not None:
        memo[key] = entry
    return entry


def for_content(store, content, spec_id=None, memo=None):
    """The domain of one artifact's steps, derived from its specification and saved areas."""
    content = content or {}
    steps = content.get("steps") or []
    if not steps:
        return fallback()
    entry = _memo_entry(store, content, spec_id, memo)
    inventory = entry["inventory"]
    if not inventory or not inventory.get("operations"):
        return fallback()
    try:
        assignments = business_areas.assignments(inventory)
    except (KeyError, TypeError, ValueError):
        return fallback()
    area_map = entry["area_map"]
    names, resolved_from_areas = [], True
    for step in steps:
        operation = (step or {}).get("operation_id")
        group = assignments.get(operation)
        if not group:
            continue
        named = area_map.get(group)
        if named is None:
            named, resolved_from_areas = business_areas.label(group), False
        if named not in names:
            names.append(named)
    if not names:
        return fallback()
    source = "areas" if resolved_from_areas and area_map else "tags"
    pairs, seen = [], {}
    for name in names:
        value = slug(name)
        if not value:
            continue
        if value in seen:
            log.warning("publication_domain_merged domain=%s kept=%s merged=%s", value, seen[value], name)
            continue
        seen[value] = name
        pairs.append((value, name))
    if not pairs:
        # No ASCII survives, but the owner's own label must not be thrown away.
        return DomainInfo(FALLBACK_DOMAIN, names[0], (FALLBACK_DOMAIN,), "fallback")
    primary, label = pairs[0]
    return DomainInfo(primary, label, tuple(value for value, _ in pairs), source)


def for_publication(store, building, row, content=None, memo=None):
    """The domain of a publication row, preferring the persisted `domain_id`.

    A stored value wins over a recomputation, so an area rename never silently relabels a tool that
    was already published. A read path never raises and never writes.
    """
    stored = (row or {}).get("domain_id") or None
    if content is None and building is not None and row and row.get("artifact_id"):
        try:
            content = building.artifact(row["artifact_id"])["content"]
        except (AppError, KeyError, TypeError, ValueError):  # a corrupt artifact must not break a list
            content = None
    info = None
    if content:
        try:
            info = for_content(store, content, memo=memo)
        except Exception:  # a label must never break a list or a call
            log.exception("publication_domain_derivation_failed artifact_id=%s", row.get("artifact_id"))
            info = None
    if stored:
        label = info.label if info and info.primary == stored else title_of(stored)
        rest = [d for d in (info.all if info else ()) if d != stored]
        if info and info.primary != stored:
            log.warning("publication_domain_stale publication_id=%s stored=%s derived=%s", row.get("id"), stored, info.primary)
        # "stored" means the slug is all that could be read back; when the artifact is available the
        # source still says how the label was derived (areas/tags/fallback).
        return DomainInfo(stored, label, (stored, *rest), info.source if info else "stored")
    if info:
        return info
    return fallback()


class _ArtifactContent:
    """Read one artifact's content for the CLI; no provider and no evidence re-check.

    A missing or corrupt artifact is reported as "not found" so `for_publication` labels the row
    `general` with `source="fallback"` instead of stopping the whole report.
    """

    def __init__(self, store):
        self.store = store

    def artifact(self, artifact_id):
        try:
            row = self.store.one("SELECT content FROM artifacts WHERE id=?", (artifact_id,))
            return dict(content=json.loads(row["content"]))
        except (AppError, TypeError, ValueError) as exc:
            raise AppError("artifact_missing", "Artifact not found or unreadable", 404) from exc


def backfill(store, building, business_id=None, apply=False):
    """Derive a domain for publications that have none; write only NULLs, only with apply=True."""
    sql = "SELECT * FROM publications WHERE domain_id IS NULL"
    args = ()
    if business_id:
        sql, args = sql + " AND business_id=?", (business_id,)
    report = []
    for row in store.all(sql + " ORDER BY published_at", args):
        info = for_publication(store, building, row)
        applied = False
        if apply:
            with store.connect(write=True) as conn:
                cursor = conn.execute("UPDATE publications SET domain_id=? WHERE id=? AND domain_id IS NULL", (info.primary, row["id"]))
                applied = cursor.rowcount == 1
        report.append(dict(id=row["id"], tool_name=row["tool_name"], domain=info.primary,
                           label=info.label, source=info.source, applied=applied))
    return report


def main(argv=None):
    """Backfill publication domains: report by default, write only with `--apply`."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m tools_service.domains",
        description="Derive and report publication domains; only NULL rows are ever written.",
    )
    parser.add_argument("--database", help="SQLite database (default: TOOLS_DATABASE_PATH)")
    parser.add_argument("--business-id", help="only this business's publications")
    parser.add_argument("--apply", action="store_true", help="persist the derived domain_id for rows that have none")
    args = parser.parse_args(argv)

    settings = Settings(database_path=args.database) if args.database else Settings()
    store = Store(settings.database_path)
    report = backfill(store, _ArtifactContent(store), business_id=args.business_id, apply=args.apply)
    if not report:
        print("No publications without a domain.")
        return 0
    for row in report:
        outcome = "applied" if row["applied"] else ("already set" if args.apply else "dry run")
        print(f'{row["id"]} {row["tool_name"]} -> {row["domain"]} '
              f'(label={row["label"]}, source={row["source"]}, {outcome})')
    changed = sum(1 for row in report if row["applied"])
    print(f'{len(report)} publication(s) without a domain; {changed} written.')
    return 0


if __name__ == "__main__":
    sys.exit(main())
