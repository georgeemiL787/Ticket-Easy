"""Scan what a Langfuse project stored for personal data, credentials and invisible characters.

The logic lives in `agent_service.eval.redteam.langfuse_scan` (unit-tested); this is the command line:

    LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... LANGFUSE_HOST=https://cloud.langfuse.com \
    python scripts/langfuse_trace_scan.py --limit 5 --wait-s 15

Exit code 0 when nothing leaked, 1 when a value was stored, 2 when the API could not be read.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent_service.eval.redteam.langfuse_scan import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
