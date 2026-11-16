"""The OpenAI-compatible client against a fake HTTP server (httpx.MockTransport): no network."""

import json
from collections.abc import Callable

import httpx
import pytest

from agent_service.adapters.llm import OpenAICompatibleLLM, parse_json_object
from agent_service.contracts.errors import InvalidLLMOutput, UpstreamError
from agent_service.ports import LLMClient

Handler = Callable[[httpx.Request], httpx.Response]


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}]})


def client(handler: Handler, **kw: object) -> OpenAICompatibleLLM:
    options: dict[str, object] = {"base_url": "http://llm.test/v1/", "model": "m1", "api_key": "sk-secret", **kw}
    return OpenAICompatibleLLM(transport=httpx.MockTransport(handler), **options)  # type: ignore[arg-type]


async def ask(llm: OpenAICompatibleLLM) -> dict[str, object]:
    return await llm.complete_json(system="be brief", user="hello", schema_hint={"a": "int"})


def test_it_satisfies_the_llm_port() -> None:
    assert isinstance(client(lambda r: reply("{}")), LLMClient)


async def test_the_request_has_the_expected_shape() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply('{"a": 1}')

    result = await client(handler).complete_json(
        system="be brief", user="hello", schema_hint={"a": "int"}, temperature=0.2
    )
    assert result == {"a": 1}
    request = seen[0]
    body = json.loads(request.content)
    assert str(request.url) == "http://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-secret"
    assert body["model"] == "m1" and body["temperature"] == 0.2
    assert body["response_format"] == {"type": "json_object"}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][0]["content"].startswith("be brief") and '"a": "int"' in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == "hello"


async def test_no_key_means_no_authorization_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply("{}")

    await ask(client(handler, api_key=None))
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('{"a": 1}', {"a": 1}),
        ('  {"a": 1}\n', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('```\n{"a": 1}\n```', {"a": 1}),
        ('{"text": "عايز ارجع"}', {"text": "عايز ارجع"}),
    ],
)
async def test_json_is_parsed_even_inside_a_code_fence(content: str, expected: dict[str, object]) -> None:
    assert await ask(client(lambda r: reply(content))) == expected


@pytest.mark.parametrize("content", ["sure, here you go", '{"a": ', "[1, 2]", '"just text"', ""])
async def test_an_answer_that_is_not_a_json_object_is_invalid_output(content: str) -> None:
    with pytest.raises(InvalidLLMOutput) as caught:
        await ask(client(lambda r: reply(content)))
    assert caught.value.raw == content


def test_parse_json_object_directly() -> None:
    assert parse_json_object('{"x": [1]}') == {"x": [1]}
    with pytest.raises(InvalidLLMOutput, match="not an object"):
        parse_json_object("[]")


HTTP_FAILURES = [
    (500, "BACKEND_UNAVAILABLE", True),
    (503, "BACKEND_UNAVAILABLE", True),
    (429, "BACKEND_UNAVAILABLE", True),
    (401, "UNAUTHORIZED", False),
    (403, "UNAUTHORIZED", False),
    (404, "BAD_REQUEST", False),
    (422, "BAD_REQUEST", False),
]


@pytest.mark.parametrize(("status", "code", "retryable"), HTTP_FAILURES)
async def test_http_errors_become_upstream_errors(status: int, code: str, retryable: bool) -> None:
    with pytest.raises(UpstreamError) as caught:
        await ask(client(lambda r: httpx.Response(status, text="nope")))
    assert (caught.value.service, caught.value.code, caught.value.retryable) == ("llm", code, retryable)


async def test_a_timeout_is_a_retryable_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(UpstreamError) as caught:
        await ask(client(handler))
    assert (caught.value.code, caught.value.retryable) == ("TIMEOUT", True)


async def test_a_connection_failure_is_backend_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(UpstreamError) as caught:
        await ask(client(handler))
    assert (caught.value.code, caught.value.retryable) == ("BACKEND_UNAVAILABLE", True)


@pytest.mark.parametrize(
    "body", [{}, {"choices": []}, {"choices": [{}]}, {"choices": [{"message": {"content": None}}]}]
)
async def test_an_unknown_response_format_is_bad_response(body: dict[str, object]) -> None:
    with pytest.raises(UpstreamError) as caught:
        await ask(client(lambda r: httpx.Response(200, json=body)))
    assert caught.value.code == "BAD_RESPONSE"


async def test_a_non_json_http_body_is_bad_response() -> None:
    with pytest.raises(UpstreamError) as caught:
        await ask(client(lambda r: httpx.Response(200, text="<html>")))
    assert caught.value.code == "BAD_RESPONSE"


async def test_a_server_without_json_mode_is_retried_once_without_it_and_remembered() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "unknown field response_format"})
        return reply('{"ok": true}')

    llm = client(handler)
    assert await ask(llm) == {"ok": True}
    assert await ask(llm) == {"ok": True}
    assert ["response_format" in b for b in bodies] == [True, False, False]  # the second question skips it at once


async def test_the_key_never_appears_in_an_error() -> None:
    with pytest.raises(UpstreamError) as caught:
        await ask(client(lambda r: httpx.Response(401, text="bad key sk-secret")))
    assert "sk-secret" not in str(caught.value) and "sk-secret" not in caught.value.message


async def test_a_restricted_first_key_is_skipped_for_the_next_key_in_the_same_call() -> None:
    """A rotation list can hold a restricted key; one bad key must not decide the run.

    The witness is the two requests the fake server saw, in order: the refused key's, then the working key's.
    """
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(key)
        if key == "restricted":
            return httpx.Response(400, json={"error": {"code": "organization_restricted"}})
        return reply('{"a": 7}')

    llm = client(handler, api_key="restricted,working")
    assert await ask(llm) == {"a": 7}
    assert seen == ["restricted", "working"]


async def test_a_revoked_key_is_skipped_for_the_next_key_too() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(key)
        if key == "revoked":
            return httpx.Response(401, json={"error": {"code": "invalid_api_key"}})
        return reply('{"a": 1}')

    assert await ask(client(handler, api_key="revoked,working")) == {"a": 1}
    assert seen == ["revoked", "working"]


async def test_every_key_being_restricted_ends_in_one_permanent_error_and_no_round_trips() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(400, json={"error": {"code": "organization_restricted"}})

    with pytest.raises(UpstreamError) as caught:
        await ask(client(handler, api_key="k1,k2,k3"))
    assert caught.value.code == "BAD_REQUEST" and caught.value.retryable is False
    assert len(seen) == 3  # each key once, no sleeping round


async def test_a_key_refused_once_is_not_asked_again_by_a_later_call() -> None:
    """A restricted key is refused permanently, so remembering it saves a request on every later call."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["authorization"].removeprefix("Bearer ")
        seen.append(key)
        if key == "restricted":
            return httpx.Response(400, json={"error": {"code": "organization_restricted"}})
        return reply('{"a": 1}')

    llm = client(handler, api_key="restricted,working")
    assert await ask(llm) == {"a": 1}
    assert await ask(llm) == {"a": 1}
    assert seen == ["restricted", "working", "working"]  # the second call did not spend a request on the dead key


async def test_when_every_key_is_refused_the_next_call_tries_the_whole_list_again() -> None:
    """The memory must not turn a temporary restriction into a permanent brick: each call walks the list."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(400, json={"error": {"code": "organization_restricted"}})

    llm = client(handler, api_key="k1,k2")
    for _ in range(2):
        with pytest.raises(UpstreamError) as caught:
            await ask(llm)
        assert caught.value.code == "BAD_REQUEST"
    assert calls == 4  # two keys on each of the two calls


async def test_a_payload_400_is_not_mistaken_for_a_key_problem() -> None:
    """Only a refusal of the credential moves to the next key; a bad field is answered with one retry (json mode)."""
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(
                400, json={"error": {"code": "invalid_request_error", "message": "response_format is not supported"}}
            )
        return reply('{"ok": true}')

    assert await ask(client(handler, api_key="a,b")) == {"ok": True}
    assert ["response_format" in body for body in bodies] == [True, False]  # one retry, not a key walk
