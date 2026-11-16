"""What the tracing SDK actually puts on the wire: the exported OTLP payload must carry no personal data.

The Langfuse read API (v2 observations) does not return observation input/output, so "the trace looks clean in the
API" cannot prove the payload was masked. This test closes that gap from the other side: it points the real Langfuse
SDK at a local HTTP server, runs one real turn and one real LLM call, flushes the exporter, and scans the bytes the
SDK sent. The witness is the request body, not the application's own report.

The masking labels are asserted too ([PHONE], [CARD], [EMAIL], [secret]) so "no PII" cannot be satisfied by an
exporter that simply dropped everything, and the captured body is asserted non-empty for the same reason.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from agent_service import observability
from agent_service.adapters.llm import OpenAICompatibleLLM
from agent_service.container import build_container
from tests.support import make_settings

PHONE = "01012345601"
CARD = "4111 1111 1111 1111"
EMAIL = "mona.hassan@example.com"
KEY = "gsk_" + "A1b2C3d4" * 5
ORDER = "NS-20790"
BIDI = "\u202e"  # the bytes of this character must never reach the tracing service


class _Capture(BaseHTTPRequestHandler):
    bodies: list[bytes] = []

    def do_GET(self) -> None:  # the SDK's auth_check reads /api/public/projects
        self._json(
            {
                "data": [
                    {
                        "id": "p1",
                        "name": "wire-test",
                        "organization": {"id": "o1", "name": "wire-org"},
                        "metadata": {},
                    }
                ]
            }
        )

    def do_POST(self) -> None:  # OTLP/HTTP trace export
        length = int(self.headers.get("content-length") or 0)
        _Capture.bodies.append(self.rfile.read(length))
        self._json({"partialSuccess": {}})

    def _json(self, payload: dict[str, object]) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args: object) -> None:
        pass  # a quiet test run


@pytest.fixture
def capture(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, list[bytes]]]:
    _Capture.bodies = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Capture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = f"http://127.0.0.1:{server.server_address[1]}"
    # Uncompressed plain protobuf is what we scan; the SDK's own env var is documented for exactly this.
    monkeypatch.setenv("LANGFUSE_OTEL_COMPRESSION", "none")
    monkeypatch.delenv("LANGFUSE_BASE_URL", raising=False)  # init_langfuse() sets LANGFUSE_HOST
    # init_langfuse() writes these three into os.environ; register them with monkeypatch so they are removed again.
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-wire-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-wire-test")
    monkeypatch.setenv("LANGFUSE_HOST", host)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setattr(observability, "_LANGFUSE_ENABLED", False)
    try:
        yield host, _Capture.bodies
    finally:
        observability._LANGFUSE_ENABLED = False
        server.shutdown()
        server.server_close()


def _llm() -> OpenAICompatibleLLM:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": json.dumps({"intent": "track"})}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
            },
        )

    return OpenAICompatibleLLM(
        base_url="http://llm.test/v1/", model="m1", api_key="sk-not-a-real-key", transport=httpx.MockTransport(handler)
    )


async def test_the_exported_otlp_payload_carries_no_personal_value_or_credential(
    capture: tuple[str, list[bytes]], tmp_path: object
) -> None:
    host, bodies = capture
    assert observability.init_langfuse("pk-lf-wire-test", "sk-lf-wire-test", host) is True

    # A real generation span: the prompt contains every kind of value the masking claims to hide.
    prompt = f"my phone is {PHONE}, my card is {CARD}, my mail is {EMAIL}, a key {KEY}, order {ORDER} is late"
    assert await _llm().complete_json(system="be brief", user=prompt + BIDI, schema_hint={"intent": "words"})

    # A real turn: the handler's own span carries the customer message and the reply.
    built = build_container(make_settings(tmp_path, fixed_today=date(2026, 9, 28)))  # type: ignore[arg-type]
    await built.orchestrator.handle_turn("shop_001", "wire-1", prompt + BIDI)

    observability.flush_langfuse()
    raw = b"".join(bodies)

    assert bodies, "the exporter sent nothing: this test would pass without proving anything"
    assert b"agent_turn" in raw and b"complete_json" in raw  # both spans really went out
    for label in (b"[PHONE]", b"[CARD]", b"[EMAIL]", b"[secret]", b"[ORDER_ID]"):
        assert label in raw, f"{label.decode()} is missing: the values were dropped instead of masked"
    for secret in (
        PHONE.encode(),
        CARD.encode(),
        CARD.replace(" ", "").encode(),
        EMAIL.encode(),
        KEY.encode(),
        ORDER.encode(),
        BIDI.encode("utf-8"),
    ):
        assert secret not in raw, f"the tracing payload still contains {secret!r}"
