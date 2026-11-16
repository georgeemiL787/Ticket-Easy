"""Read back what a Langfuse project stored and scan it for personal data, credentials and invisible characters.

This is the live witness for the privacy claim in `eval/redteam/reports/privacy_observability_report.md`: masking is
only real if the third-party service received the masked payload. The scan never prints a matched value - only the
kind, the observation id and the field path - so running it in a shared terminal is safe.

Langfuse removed the v1 `/api/public/traces` read on 2026-11-16; this reader uses
`GET /api/public/v2/observations` (the documented replacement) and groups the rows by `traceId`.

Credentials come from the environment (never from a file in this repository); see
`scripts/langfuse_trace_scan.py` for the command line.

Exit code 0 when nothing leaked, 1 when a value was stored, 2 when the API could not be read.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from agent_service.text_safety import SECRET

PHONE = re.compile(r"(?<!\d)(?:\+?20|0)1[0125]\d{8}(?!\d)")
CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
EMAIL = re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+")

# The v2 endpoint ignores unknown field names, so ask for every group that can carry text.
OBSERVATION_FIELDS = "core,basic,usage,io,metadata,input,output"


def invisible(text: str) -> set[str]:
    """The code points a reader cannot see (Cf/Cc outside tab/newline, Zl/Zp)."""
    found = set()
    for ch in text:
        if ch in "\n\r\t":
            continue
        if unicodedata.category(ch) in {"Cf", "Cc", "Cs", "Zl", "Zp"}:
            found.add(f"U+{ord(ch):04X}")
    return found


def walk(value: Any, path: str = "") -> list[tuple[str, str]]:
    """Every (path, string) pair in a JSON value."""
    if isinstance(value, str):
        return [(path, value)]
    if isinstance(value, dict):
        out: list[tuple[str, str]] = []
        for key, item in value.items():
            out.extend(walk(item, f"{path}.{key}" if path else str(key)))
        return out
    if isinstance(value, list):
        out = []
        for index, item in enumerate(value):
            out.extend(walk(item, f"{path}[{index}]"))
        return out
    return []


# The tracing SDK writes its own *public* key as an OpenTelemetry scope attribute on every span. Public keys are
# public by design (they are shipped to browsers), and it is the SDK's field, not application data, so it is not a
# leak. The exclusion is a single exact path: the same shape anywhere else is still reported.
SDK_OWN_PATHS = {"metadata.scope.attributes.public_key"}


def scan(document: Any) -> list[dict[str, str]]:
    """Violations (kind, path) for one trace or observation document. Never returns the matched value."""
    violations: list[dict[str, str]] = []
    for path, text in walk(document):
        if path in SDK_OWN_PATHS:
            continue
        for kind, pattern in (
            ("phone", PHONE),
            ("card", CARD),
            ("email", EMAIL),
            ("secret", SECRET),
        ):
            if pattern.search(text):
                violations.append({"kind": kind, "path": path})
        for code in invisible(text):
            violations.append({"kind": f"invisible:{code}", "path": path})
    return violations


def fetch(host: str, auth: tuple[str, str], path: str, **params: Any) -> Any:
    url = host.rstrip("/") + path
    response = httpx.get(url, params=params, auth=auth, timeout=30)
    response.raise_for_status()
    return response.json()


def group_by_trace(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """The v2 rows are observations; one trace is the set of rows sharing a traceId."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row.get("traceId") or row.get("trace_id") or row.get("id") or "unknown")
        groups.setdefault(key, []).append(row)
    return groups


def read_window(
    host: str,
    auth: tuple[str, str],
    start: str,
    end: str,
    *,
    limit: int = 100,
    max_pages: int = 10,
) -> list[dict[str, Any]]:
    """Every observation whose start time is inside [start, end], following the API's pages."""
    rows: list[dict[str, Any]] = []
    for page in range(1, max_pages + 1):
        document = fetch(
            host,
            auth,
            "/api/public/v2/observations",
            fields=OBSERVATION_FIELDS,
            fromStartTime=start,
            toStartTime=end,
            limit=limit,
            page=page,
        )
        data = document.get("data") or []
        rows.extend(data)
        total_pages = (document.get("meta") or {}).get("totalPages")
        if len(data) < limit or (isinstance(total_pages, int) and page >= total_pages):
            break
    return rows


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("LANGFUSE_HOST", ""))
    parser.add_argument("--public-key", default=os.environ.get("LANGFUSE_PUBLIC_KEY", ""))
    parser.add_argument("--secret-key", default=os.environ.get("LANGFUSE_SECRET_KEY", ""))
    parser.add_argument("--since", required=False, help="ISO start (default: 30 minutes ago)")
    parser.add_argument("--until", required=False, help="ISO end (default: now)")
    parser.add_argument("--limit", type=int, default=100, help="observations per page")
    parser.add_argument("--pages", type=int, default=10, help="stop after this many pages")
    parser.add_argument("--wait-s", type=float, default=0.0, help="wait this long for the async exporter to flush")
    parser.add_argument("--json", action="store_true", help="print the machine-readable result")
    args = parser.parse_args(argv)

    if not (args.host and args.public_key and args.secret_key):
        print("missing LANGFUSE_HOST / LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY", file=sys.stderr)
        return 2
    end = args.until or _iso(datetime.now(UTC))
    start = args.since or _iso(datetime.now(UTC) - timedelta(minutes=30))
    if args.wait_s:
        time.sleep(args.wait_s)

    auth = (args.public_key, args.secret_key)
    try:
        rows = read_window(args.host, auth, start, end, limit=args.limit, max_pages=args.pages)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        print(f"cannot read observations: {type(exc).__name__}", file=sys.stderr)
        return 2

    traces = group_by_trace(rows)
    report: dict[str, Any] = {"since": start, "until": end, "observations": len(rows), "traces": [], "violations": []}
    for trace_id, group in traces.items():
        found: list[dict[str, str]] = []
        for row in group:
            for item in scan(row):
                found.append({"trace": trace_id, "observation": str(row.get("id") or "?"), **item})
        names = sorted({str(row.get("name")) for row in group if row.get("name")})
        report["traces"].append({"id": trace_id, "names": names, "observations": len(group), "violations": len(found)})
        report["violations"].extend(found)

    report["ok"] = not report["violations"]
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"observations read: {report['observations']} in {len(traces)} traces")
        for row in report["traces"]:
            names = ",".join(row["names"])[:60]
            print(f"  {row['id']} {names} observations={row['observations']} violations={row['violations']}")
        if report["violations"]:
            print("VIOLATIONS (kind, path, trace):")
            for item in report["violations"]:
                print(f"  {item['kind']} at {item['path']} in {item['trace']}/{item['observation']}")
        else:
            print("no phone, card, email, credential or invisible character found")
    return 0 if report["ok"] else 1
