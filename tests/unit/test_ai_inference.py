"""The inference client against a mocked Ollama: request shape, parsing and every failure mode."""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from ztnms.core.config import Settings
from ztnms.modules.ai.inference import InferenceError, OllamaBackend, backend_from


def backend(handler: Any, model: str = "m1") -> OllamaBackend:
    """``handler(method, url, body)`` -> (status, json) stands in for the network."""
    return OllamaBackend(
        "http://ollama.test:11434/",
        model,
        http=lambda method, url, body, _timeout: handler(method, url, body),
    )


async def test_chat_sends_the_documented_request_and_parses_content() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any) -> tuple[int, Any]:
        seen.update(method=method, url=url, body=body)
        return 200, {"message": {"role": "assistant", "content": "hola"}}

    reply = await backend(handler).chat(
        [{"role": "user", "content": "q"}], schema={"type": "object"}, max_tokens=50
    )
    assert reply.content == "hola"
    assert reply.tool_calls == ()
    assert (seen["method"], seen["url"]) == ("POST", "http://ollama.test:11434/api/chat")
    body = seen["body"]
    assert body["model"] == "m1"
    assert body["stream"] is False
    assert body["options"] == {"temperature": 0, "num_predict": 50}
    assert body["format"] == {"type": "object"}
    assert "tools" not in body
    assert "num_thread" not in body["options"]  # unset: the server chooses


async def test_num_thread_is_sent_only_when_configured() -> None:
    seen: dict[str, Any] = {}

    def handler(method: str, url: str, body: Any) -> tuple[int, Any]:
        seen.update(body=body)
        return 200, {"message": {"role": "assistant", "content": "ok"}}

    b = OllamaBackend(
        "http://ollama.test:11434",
        "m1",
        num_thread=8,
        http=lambda m, u, body, _t: handler(m, u, body),
    )
    await b.chat([{"role": "user", "content": "q"}], max_tokens=10)
    assert seen["body"]["options"] == {"temperature": 0, "num_thread": 8, "num_predict": 10}


async def test_chat_parses_tool_calls_and_passes_the_tool_definitions() -> None:
    tool = {"type": "function", "function": {"name": "node_status", "parameters": {}}}

    def handler(method: str, url: str, body: Any) -> tuple[int, Any]:
        assert body["tools"] == [tool]
        call = {"function": {"name": "node_status", "arguments": {"node": "7"}}}
        return 200, {"message": {"content": "", "tool_calls": [call]}}

    reply = await backend(handler).chat([{"role": "user", "content": "q"}], tools=[tool])
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [("node_status", {"node": "7"})]


@pytest.mark.parametrize(
    ("status", "needle"),
    [(404, "no está disponible"), (500, "respondió 500")],
)
async def test_http_errors_become_inference_errors(status: int, needle: str) -> None:
    with pytest.raises(InferenceError, match=needle):
        await backend(lambda m, u, b: (status, None)).chat([{"role": "user", "content": "q"}])


async def test_unreachable_server_and_malformed_reply_are_inference_errors() -> None:
    def down(method: str, url: str, body: Any) -> tuple[int, Any]:
        raise InferenceError("el modelo no responde (URLError)")

    with pytest.raises(InferenceError, match="no responde"):
        await backend(down).chat([{"role": "user", "content": "q"}])
    with pytest.raises(InferenceError, match="formato inesperado"):
        await backend(lambda m, u, b: (200, {"unexpected": 1})).chat(
            [{"role": "user", "content": "q"}]
        )


async def test_available_needs_the_server_and_the_configured_model() -> None:
    def tags(names: list[str]) -> Any:
        return lambda m, u, b: (200, {"models": [{"name": n} for n in names]})

    assert await backend(tags(["m1"])).available() is True
    assert await backend(tags(["m1:latest"])).available() is True
    assert await backend(tags(["other"])).available() is False
    assert await backend(lambda m, u, b: (200, None)).available() is False

    def down(method: str, url: str, body: Any) -> tuple[int, Any]:
        raise InferenceError("el modelo no responde (URLError)")

    assert await backend(down).available() is False  # never raises


@pytest.fixture
def server() -> Iterator[str]:
    """A real local HTTP server speaking just enough of Ollama: the standard-library path."""
    seen: list[tuple[str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, status: int, payload: Any) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            seen.append(("GET", self.path))
            self._send(200, {"models": [{"name": "m1"}]})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(("POST", self.path))
            if body["model"] == "missing":
                self._send(404, {"error": "not found"})
            else:
                self._send(200, {"message": {"content": "pong"}})

        def log_message(self, *args: object) -> None:
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


async def test_the_default_client_talks_http_with_the_standard_library(server: str) -> None:
    b = OllamaBackend(server, "m1", timeout_s=5)
    assert await b.available() is True
    assert (await b.chat([{"role": "user", "content": "hi"}])).content == "pong"
    with pytest.raises(InferenceError, match="no está disponible"):
        await OllamaBackend(server, "missing", timeout_s=5).chat([{"role": "user", "content": "q"}])
    with pytest.raises(InferenceError, match="no responde"):
        await OllamaBackend("http://127.0.0.1:1", "m1", timeout_s=2).chat(
            [{"role": "user", "content": "q"}]
        )
    assert await OllamaBackend("http://127.0.0.1:1", "m1").available() is False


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
    assert backend_from(settings_for(ai_num_thread=0)).num_thread == 0  # type: ignore[union-attr]
    tuned = backend_from(settings_for(ai_num_thread=8))
    assert isinstance(tuned, OllamaBackend)
    assert tuned.num_thread == 8
    with pytest.raises(ValueError, match="num_thread"):
        settings_for(ai_num_thread=-1)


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
