"""Load services/agent/.env then start the chat API (preserves comma-separated Groq keys)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"


def load_dotenv(path: Path) -> int:
    if not path.is_file():
        raise SystemExit(f"missing {path}")
    loaded = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key:
            continue
        os.environ[key] = value
        loaded += 1
    return loaded


def main() -> None:
    n = load_dotenv(ENV_PATH)
    keys = [k for k in os.environ.get("AGENT_LLM_API_KEY", "").split(",") if k.strip()]
    print(
        f"loaded_env_vars={n} AGENT_LLM={os.environ.get('AGENT_LLM')} "
        f"model={os.environ.get('AGENT_LLM_MODEL')} groq_keys={len(keys)}",
        flush=True,
    )
    sys.path.insert(0, str(ROOT / "src"))
    os.chdir(ROOT)
    uvicorn.run("agent_service.api.app:app", host="127.0.0.1", port=8010)


if __name__ == "__main__":
    main()
