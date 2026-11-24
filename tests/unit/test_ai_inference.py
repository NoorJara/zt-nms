"""The inference client against a mocked Ollama: request shape, parsing and every failure mode."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from ztnms.core.config import Settings
from ztnms.modules.ai.inference import InferenceError, OllamaBackend, backend_from


def backend(handler: Any, model: str = "m1") -> OllamaBackend:
    return OllamaBackend("http://ollama.test:11434/", model, transport=httpx.MockTransport(handler))


async def test_chat_sends_the_documented_request_and_parses_content() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "hola"}})

    reply = await backend(handler).chat(
        [{"role": "user", "content": "q"}], schema={"type": "object"}, max_tokens=50
    )
    assert reply.content == "hola"
    assert reply.tool_calls == ()
    assert seen["url"] == "http://ollama.test:11434/api/chat"
    body = seen["body"]
    assert body["model"] == "m1"
    assert body["stream"] is False
    assert body["options"] == {"temperature": 0, "num_predict": 50}
    assert body["format"] == {"type": "object"}
    assert "tools" not in body


async def test_chat_parses_tool_calls_and_passes_the_tool_definitions() -> None:
    tool = {"type": "function", "function": {"name": "node_status", "parameters": {}}}

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["tools"] == [tool]
        call = {"function": {"name": "node_status", "arguments": {"node": "7"}}}
        return httpx.Response(200, json={"message": {"content": "", "tool_calls": [call]}})

    reply = await backend(handler).chat([{"role": "user", "content": "q"}], tools=[tool])
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [("node_status", {"node": "7"})]


@pytest.mark.parametrize(
    ("status", "needle"),
    [(404, "no está disponible"), (500, "respondió 500")],
)
async def test_http_errors_become_inference_errors(status: int, needle: str) -> None:
    b = backend(lambda r: httpx.Response(status, json={"error": "x"}))
    with pytest.raises(InferenceError, match=needle):
        await b.chat([{"role": "user", "content": "q"}])


async def test_unreachable_server_and_malformed_reply_are_inference_errors() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(InferenceError, match="no responde"):
        await backend(down).chat([{"role": "user", "content": "q"}])
    with pytest.raises(InferenceError, match="formato inesperado"):
        await backend(lambda r: httpx.Response(200, json={"unexpected": 1})).chat(
            [{"role": "user", "content": "q"}]
        )


async def test_available_needs_the_server_and_the_configured_model() -> None:
    def tags(names: list[str]) -> Any:
        return lambda r: httpx.Response(200, json={"models": [{"name": n} for n in names]})

    assert await backend(tags(["m1"])).available() is True
    assert await backend(tags(["m1:latest"])).available() is True
    assert await backend(tags(["other"])).available() is False

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert await backend(down).available() is False  # never raises


def settings_for(**kw: Any) -> Settings:
    base: dict[str, Any] = {
        "ai_enabled": True,
        "ai_backend": "ollama",
        "ai_ollama_url": "http://gpu.lan:11500",
        "ai_model": "x",
    }
    return Settings(**{**base, **kw})


def test_backend_from_settings() -> None:
    assert backend_from(Settings()) is None  # off by default: no model needed
    assert backend_from(None) is None
    assert backend_from(settings_for(ai_enabled=False)) is None  # the AI switch is off
    assert backend_from(settings_for(ai_backend="none")) is None
    assert backend_from(settings_for(ai_model="")) is None  # a model name is required
    b = backend_from(settings_for())
    assert isinstance(b, OllamaBackend)
    assert (b.base_url, b.model, b.timeout_s) == ("http://gpu.lan:11500", "x", 180.0)
    assert backend_from(settings_for(ai_ollama_url="http://gpu.lan/")) is not None


@pytest.mark.parametrize(
    "url",
    [
        "",
        "gpu.lan:11434",
        "ftp://gpu.lan",
        "http://gpu.lan:11434/api/chat",
        "http://user:pw@gpu.lan:11434",
        "http://gpu.lan:11434?x=1",
    ],
)
def test_an_unusable_url_disables_the_backend_instead_of_guessing(url: str) -> None:
    assert backend_from(settings_for(ai_ollama_url=url)) is None
