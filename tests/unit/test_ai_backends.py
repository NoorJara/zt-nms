"""External-API backend (Anthropic Messages) and the web-chosen backend configuration: request
shape, message translation, every failure mode, validation and encryption of the key."""

from __future__ import annotations

import json
from typing import Any

import pytest

from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox, generate_key
from ztnms.core.models import AiBackendConfig
from ztnms.modules.ai import backend_config as bc
from ztnms.modules.ai.inference import (
    AnthropicBackend,
    InferenceError,
    OllamaBackend,
    _urllib_http,
    anthropic_messages,
)

KEY = "sk-ant-test-0123456789"


def anth(handler: Any) -> AnthropicBackend:
    return AnthropicBackend(
        "https://api.example.test/",
        "claude-test",
        KEY,
        http=lambda method, url, body, _t, headers: handler(method, url, body, headers),
    )


async def test_chat_request_shape_headers_and_text_reply() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        seen.update(method=method, url=url, body=body, headers=headers)
        return 200, {"content": [{"type": "text", "text": "hola"}]}

    reply = await anth(handler).chat(
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "q"}], max_tokens=77
    )
    assert reply.content == "hola"
    assert reply.model == "claude-test"
    assert (seen["method"], seen["url"]) == ("POST", "https://api.example.test/v1/messages")
    assert seen["headers"]["x-api-key"] == KEY
    assert seen["headers"]["anthropic-version"]
    body = seen["body"]
    assert body["system"] == "sys"
    assert body["max_tokens"] == 77
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "q"}]}]
    assert KEY not in json.dumps(body)  # the key only travels in the header


async def test_tools_are_translated_and_tool_use_parsed() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        seen["body"] = body
        return 200, {
            "content": [
                {"type": "text", "text": "voy"},
                {"type": "tool_use", "id": "t1", "name": "node_status", "input": {"node": "5"}},
            ]
        }

    tools = [
        {
            "type": "function",
            "function": {
                "name": "node_status",
                "description": "d",
                "parameters": {"type": "object"},
            },
        }
    ]
    reply = await anth(handler).chat([{"role": "user", "content": "q"}], tools=tools)
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [("node_status", {"node": "5"})]
    assert seen["body"]["tools"] == [
        {"name": "node_status", "description": "d", "input_schema": {"type": "object"}}
    ]
    assert "tool_choice" not in seen["body"]


async def test_schema_forces_one_tool_and_returns_its_input_as_json() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        seen["body"] = body
        return 200, {
            "content": [{"type": "tool_use", "id": "t", "name": "answer", "input": {"claims": []}}]
        }

    schema = {"type": "object", "properties": {"claims": {"type": "array"}}}
    reply = await anth(handler).chat([{"role": "user", "content": "q"}], schema=schema)
    assert json.loads(reply.content) == {"claims": []}
    assert reply.tool_calls == ()
    assert seen["body"]["tool_choice"] == {"type": "tool", "name": "answer"}
    assert seen["body"]["tools"][0]["input_schema"] == schema


def test_history_translation_pairs_every_tool_use_with_a_result() -> None:
    history = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "q"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "a", "arguments": {"x": 1}}},
                {"function": {"name": "b", "arguments": {}}},
            ],
        },
        {"role": "tool", "tool_name": "a", "content": "resultado a"},  # «b» never ran
        {"role": "user", "content": "final"},
    ]
    system, turns = anthropic_messages(history)
    assert system == "sys"
    assert [t["role"] for t in turns] == ["user", "assistant", "user"]
    uses = [b for b in turns[1]["content"] if b["type"] == "tool_use"]
    results = [b for b in turns[2]["content"] if b["type"] == "tool_result"]
    assert {u["id"] for u in uses} == {r["tool_use_id"] for r in results}
    by_id = {r["tool_use_id"]: r["content"] for r in results}
    assert by_id[uses[0]["id"]] == "resultado a"
    assert by_id[uses[1]["id"]] == "No se ejecutó."
    assert turns[2]["content"][-1] == {"type": "text", "text": "final"}  # results come first


@pytest.mark.parametrize(
    ("status", "fragment"),
    [(401, "credencial"), (403, "credencial"), (404, "modelo"), (429, "limitó"), (500, "500")],
)
async def test_http_failures_become_inference_errors_without_the_key(
    status: int, fragment: str
) -> None:
    b = anth(lambda *_a: (status, None))
    with pytest.raises(InferenceError, match=fragment) as err:
        await b.chat([{"role": "user", "content": "q"}])
    assert KEY not in str(err.value)


async def test_unreachable_and_malformed_answers_are_inference_errors() -> None:
    def boom(*_a: Any) -> tuple[int, Any]:
        raise InferenceError("el modelo no responde (TimeoutError)")

    with pytest.raises(InferenceError):
        await anth(boom).chat([{"role": "user", "content": "q"}])
    for odd in ({}, {"content": [{"type": "text"}]}, {"content": None}):
        with pytest.raises(InferenceError, match="formato"):
            await anth(lambda *_a, odd=odd: (200, odd)).chat([{"role": "user", "content": "q"}])


async def test_available_checks_the_model_and_never_raises() -> None:
    paths: list[str] = []

    def ok(method: str, url: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        paths.append(url)
        return 200, {"id": "claude-test"}

    assert await anth(ok).available() is True
    assert paths == ["https://api.example.test/v1/models/claude-test"]
    assert await anth(lambda *_a: (401, None)).available() is False

    def boom(*_a: Any) -> tuple[int, Any]:
        raise InferenceError("x")

    assert await anth(boom).available() is False


def test_repr_never_shows_the_key() -> None:
    assert KEY not in repr(anth(lambda *_a: (200, {})))


# --- configuration -------------------------------------------------------------------------------


def data(**kw: Any) -> bc.BackendInput:
    base: dict[str, Any] = {
        "backend": "anthropic",
        "base_url": "",
        "model": "claude-test",
        "api_key": KEY,
        "ack_external": True,
    }
    return bc.BackendInput(**{**base, **kw})


def test_validation_of_each_backend() -> None:
    assert bc.validate(data(backend="none"), None) == ("", "")
    assert bc.validate(data(backend="ollama", base_url="http://gpu.lan:11434/"), None) == (
        "http://gpu.lan:11434",
        "claude-test",
    )
    assert bc.validate(data(), None) == ("https://api.anthropic.com", "claude-test")
    for bad in (
        data(backend="ollama", base_url="ftp://x"),
        data(backend="ollama", base_url="http://u:p@x:1"),
        data(backend="ollama", base_url=""),
        data(model=""),
        data(model="a b"),
        data(base_url="http://api.example.test"),  # the key never travels in clear text
        data(base_url="https://api.example.test/v1"),
        data(base_url="https://u:p@api.example.test"),
        data(ack_external=False),  # evidence leaves the installation: explicit consent
        data(api_key=""),  # first time: a key is required
        data(api_key="short"),
        data(api_key="has space in it 12345"),
    ):
        with pytest.raises(bc.BackendFormError):
            bc.validate(bad, None)


def test_a_stored_key_is_kept_only_for_the_same_host() -> None:
    box = SecretBox(generate_key())
    row = AiBackendConfig(
        id=1, backend="anthropic", base_url="https://api.anthropic.com", model="m",
        secret_enc=box.encrypt(KEY),
    )  # fmt: skip
    assert bc.validate(data(api_key=""), row) == ("https://api.anthropic.com", "claude-test")
    with pytest.raises(bc.BackendFormError, match="servidor"):
        bc.validate(data(api_key="", base_url="https://evil.example.test"), row)


@pytest.mark.parametrize(
    "typed",
    [
        "https://API.Anthropic.COM",  # host case is not a different destination
        "https://api.anthropic.com:443",  # the default HTTPS port written out
        "https://API.anthropic.com:443/",
        "  https://api.anthropic.com  ",
    ],
)
def test_the_same_effective_destination_keeps_the_stored_key(typed: str) -> None:
    box = SecretBox(generate_key())
    row = AiBackendConfig(
        id=1, backend="anthropic", base_url="https://api.anthropic.com", model="m",
        secret_enc=box.encrypt(KEY),
    )  # fmt: skip
    assert bc.validate(data(api_key="", base_url=typed), row)[0] == "https://api.anthropic.com"
    # a row saved by an earlier version, not normalised, compares equal too
    old = AiBackendConfig(
        id=1, backend="anthropic", base_url="https://API.anthropic.com:443", model="m",
        secret_enc=box.encrypt(KEY),
    )  # fmt: skip
    assert bc.validate(data(api_key="", base_url=""), old)[0] == "https://api.anthropic.com"


@pytest.mark.parametrize(
    "typed",
    [
        "https://api.anthropic.com:8443",  # another port is another service
        "https://api.anthropic.com.evil.test",
        "https://api.anthropic.co",
        "https://api.anthropic.com:80x",  # not a port
        "https://api.anthropic.com:99999",
    ],
)
def test_a_different_effective_destination_still_asks_for_the_key(typed: str) -> None:
    box = SecretBox(generate_key())
    row = AiBackendConfig(
        id=1, backend="anthropic", base_url="https://api.anthropic.com", model="m",
        secret_enc=box.encrypt(KEY),
    )  # fmt: skip
    with pytest.raises(bc.BackendFormError):
        bc.validate(data(api_key="", base_url=typed), row)


def test_normalisation_of_the_external_url() -> None:
    from ztnms.modules.ai.inference import valid_external_url

    assert valid_external_url("https://API.Example.test:443/") == "https://api.example.test"
    assert valid_external_url("https://api.example.test:8443") == "https://api.example.test:8443"
    assert valid_external_url("https://[::1]:443") == "https://[::1]"
    assert valid_external_url("https://[::1]:8443") == "https://[::1]:8443"
    assert valid_external_url("http://api.example.test") is None
    assert valid_external_url("https://api.example.test:abc") is None


def test_build_decrypts_the_key_and_fails_closed() -> None:
    box = SecretBox(generate_key())
    row = AiBackendConfig(
        id=1, backend="anthropic", base_url="https://api.anthropic.com", model="m",
        secret_enc=box.encrypt(KEY),
    )  # fmt: skip
    assert KEY.encode() not in row.secret_enc  # type: ignore[operator]
    built = bc.build(row, Settings(), box)
    assert isinstance(built, AnthropicBackend)
    assert built._key == KEY
    assert bc.build(row, Settings(), SecretBox(generate_key())) is None  # another key: no backend
    assert bc.build(row, Settings(), None) is None
    row.secret_enc = None
    assert bc.build(row, Settings(), box) is None
    row.backend = "none"
    assert bc.build(row, Settings(), box) is None
    row.backend, row.base_url = "ollama", "http://gpu.lan:11434"
    assert isinstance(bc.build(row, Settings(), box), OllamaBackend)


async def test_forced_answer_declares_the_tools_the_history_already_used() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        seen["body"] = body
        return 200, {"content": [{"type": "tool_use", "id": "t", "name": "answer", "input": {}}]}

    history = [
        {"role": "user", "content": "q"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "a", "arguments": {}}}],
        },
        {"role": "tool", "tool_name": "a", "content": "r"},
        {"role": "user", "content": "final"},
    ]
    await anth(handler).chat(history, schema={"type": "object"})
    names = [t["name"] for t in seen["body"]["tools"]]
    assert names == ["answer", "a"]
    assert seen["body"]["tool_choice"] == {"type": "tool", "name": "answer"}


def test_model_http_does_not_follow_redirects_nor_forward_the_key() -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[str] = []

    class Target(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(self.headers.get("x-api-key", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: object) -> None:
            return None

    target = HTTPServer(("127.0.0.1", 0), Target)

    class Source(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/x")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return None

    source = HTTPServer(("127.0.0.1", 0), Source)
    for srv in (target, source):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        status, _ = _urllib_http(
            "POST",
            f"http://127.0.0.1:{source.server_port}/a",
            {},
            5.0,
            {"x-api-key": "sk-secret"},
        )
    finally:
        source.shutdown()
        target.shutdown()
    assert status == 307
    assert seen == []
