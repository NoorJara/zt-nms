"""Inference backends of the assistant's agent (M15, ADR-081).

``Backend`` is the whole contract: one chat call that may return tool calls or JSON constrained by
a schema. :class:`OllamaBackend` talks to an Ollama server over HTTP; a dedicated GPU or an
external API is another class with the same two methods. Nothing here knows about zt-nms' data or
tools, and no failure of a backend may reach the rest of the product: callers get an
:class:`InferenceError` and fall back to the rule-based assistant.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from ztnms.core.config import AIBackend, Settings


class InferenceError(RuntimeError):
    """The backend is unconfigured, unreachable, or answered something unusable."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Reply:
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    model: str = ""


class Backend(Protocol):
    name: str
    model: str

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> Reply:
        """One turn. ``tools`` are function definitions; ``schema`` forces a JSON answer;
        ``max_tokens`` bounds the generation."""
        ...

    async def available(self) -> bool:
        """True when the server answers and has the configured model. Never raises."""
        ...


# An HTTP call is (method, url, JSON body or None, timeout) -> (status, parsed JSON). The default
# uses the standard library only: the product image has no HTTP client library (and none is added
# for this); tests inject their own function.
Http = Callable[[str, str, dict[str, Any] | None, float], tuple[int, Any]]


# The external-API variant also carries request headers (the credential travels in one).
HttpH = Callable[[str, str, dict[str, Any] | None, float, dict[str, str]], tuple[int, Any]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: urllib would forward the headers (``x-api-key``) to the new host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _urllib_http(
    method: str,
    url: str,
    body: dict[str, Any] | None,
    timeout: float,
    headers: dict[str, str] | None = None,
    *,
    proxy: bool = False,
) -> tuple[int, Any]:
    if not url.startswith(
        ("http://", "https://")
    ):  # backend_from already checked: defence in depth
        raise InferenceError("la URL del modelo debe ser http o https")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    # A LAN service (Ollama) never goes through a proxy; an external API honours the environment's.
    handlers: tuple[Any, ...] = (_NoRedirect(),) + (
        () if proxy else (urllib.request.ProxyHandler({}),)
    )
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise InferenceError(f"el modelo no responde ({type(exc).__name__})") from None


class OllamaBackend:
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_s: float = 120.0,
        num_thread: int = 0,
        http: Http | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.num_thread = num_thread
        self._http = http or _urllib_http

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None, limit_s: float
    ) -> tuple[int, Any]:
        return await asyncio.to_thread(self._http, method, f"{self.base_url}{path}", body, limit_s)

    async def available(self) -> bool:
        try:
            status, data = await self._call("GET", "/api/tags", None, 3.0)
            if status != 200:
                return False
            names = {m.get("name") for m in data.get("models", [])}
        except (InferenceError, AttributeError, TypeError):
            return False
        return self.model in names or f"{self.model}:latest" in names

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> Reply:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0},  # the same evidence should give the same answer
        }
        if self.num_thread > 0:
            body["options"]["num_thread"] = self.num_thread
        if max_tokens:
            body["options"]["num_predict"] = max_tokens
        if tools:
            body["tools"] = tools
        if schema:
            body["format"] = schema
        status, data = await self._call("POST", "/api/chat", body, self.timeout_s)
        if status == 404:
            raise InferenceError(f"el modelo «{self.model}» no está disponible en el servidor")
        if status != 200:
            raise InferenceError(f"el servidor del modelo respondió {status}")
        try:
            message = data["message"]
            calls = tuple(
                ToolCall(str(c["function"]["name"]), dict(c["function"].get("arguments") or {}))
                for c in message.get("tool_calls") or ()
            )
            return Reply(str(message.get("content") or ""), calls, self.model)
        except (KeyError, TypeError, ValueError):
            raise InferenceError("respuesta del modelo con formato inesperado") from None


def _external_http(
    method: str, url: str, body: dict[str, Any] | None, timeout: float, headers: dict[str, str]
) -> tuple[int, Any]:
    return _urllib_http(method, url, body, timeout, headers, proxy=True)


ANTHROPIC_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"
_ANSWER_TOOL = "answer"


def anthropic_messages(
    messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Translate the agent's chat history (Ollama shape) into Anthropic's: the system prompt apart,
    tool calls as ``tool_use`` blocks and their results as ``tool_result`` blocks of one user turn.
    A call that never got a result is closed with a note, as the API requires every one answered."""
    system: list[str] = []
    out: list[dict[str, Any]] = []
    pending: list[tuple[str, str]] = []  # (tool_use id, name) awaiting a result
    results: list[dict[str, Any]] = []
    counter = 0

    def flush() -> None:
        nonlocal results
        for use_id, _name in pending:
            results.append(
                {"type": "tool_result", "tool_use_id": use_id, "content": "No se ejecutó."}
            )
        pending.clear()
        if results:
            out.append({"role": "user", "content": results})
        results = []

    for m in messages:
        role = m.get("role")
        text = str(m.get("content") or "")
        if role == "system":
            system.append(text)
        elif role == "assistant":
            flush()
            blocks: list[dict[str, Any]] = [{"type": "text", "text": text}] if text.strip() else []
            for call in m.get("tool_calls") or ():
                counter += 1
                fn = call["function"]
                use_id = f"toolu_{counter:04d}"
                pending.append((use_id, str(fn["name"])))
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": use_id,
                        "name": fn["name"],
                        "input": dict(fn.get("arguments") or {}),
                    }
                )
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "."}]})
        elif role == "tool":
            name = str(m.get("tool_name") or "")
            index = next((i for i, (_u, n) in enumerate(pending) if n == name), 0)
            if pending:
                use_id, _ = pending.pop(index)
                results.append({"type": "tool_result", "tool_use_id": use_id, "content": text})
        else:  # user
            tool_results, results = results, []
            for use_id, _name in pending:
                tool_results.append(
                    {"type": "tool_result", "tool_use_id": use_id, "content": "No se ejecutó."}
                )
            pending.clear()
            content: list[dict[str, Any]] = [*tool_results, {"type": "text", "text": text}]
            out.append({"role": "user", "content": content})
    flush()
    return "\n\n".join(system), out


class AnthropicBackend:
    """The Anthropic Messages API (or a gateway that speaks it) over HTTPS with the standard
    library. The key is only ever sent as the ``x-api-key`` header of calls to ``base_url``."""

    name = "anthropic"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        *,
        timeout_s: float = 120.0,
        http: HttpH | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._key = api_key
        self._http = http or _external_http

    def __repr__(self) -> str:
        return f"AnthropicBackend({self.base_url}, {self.model}, <key hidden>)"

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None, limit_s: float
    ) -> tuple[int, Any]:
        headers = {"x-api-key": self._key, "anthropic-version": ANTHROPIC_VERSION}
        return await asyncio.to_thread(
            self._http, method, f"{self.base_url}{path}", body, limit_s, headers
        )

    async def available(self) -> bool:
        try:
            status, _ = await self._call("GET", f"/v1/models/{self.model}", None, 5.0)
        except InferenceError:
            return False
        return status == 200

    @staticmethod
    def _failure(status: int) -> InferenceError:
        if status in (401, 403):
            return InferenceError(f"el servicio externo rechazó la credencial ({status})")
        if status == 404:
            return InferenceError("el modelo configurado no existe en el servicio externo")
        if status == 429:
            return InferenceError("el servicio externo limitó las consultas (429)")
        return InferenceError(f"el servicio externo respondió {status}")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> Reply:
        system, turns = anthropic_messages(messages)
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or 1024,
            "messages": turns,
        }
        if system:
            body["system"] = system
        if schema:  # forced JSON: the answer is the input of a single mandatory tool
            used = {  # the API wants every tool the history mentions to be declared
                b["name"]
                for t in turns
                if isinstance(t["content"], list)
                for b in t["content"]
                if b.get("type") == "tool_use" and b["name"] != _ANSWER_TOOL
            }
            body["tools"] = [
                {
                    "name": _ANSWER_TOOL,
                    "description": "Entrega la respuesta final con este formato.",
                    "input_schema": schema,
                },
                *(
                    {"name": n, "description": "(ya usada)", "input_schema": {"type": "object"}}
                    for n in sorted(used)
                ),
            ]
            body["tool_choice"] = {"type": "tool", "name": _ANSWER_TOOL}
        elif tools:
            body["tools"] = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "input_schema": t["function"]["parameters"],
                }
                for t in tools
            ]
        status, data = await self._call("POST", "/v1/messages", body, self.timeout_s)
        if status != 200:
            raise self._failure(status)
        try:
            text_parts: list[str] = []
            calls: list[ToolCall] = []
            answer: str | None = None
            for block in data["content"]:
                if block["type"] == "text":
                    text_parts.append(str(block["text"]))
                elif block["type"] == "tool_use":
                    if schema and block["name"] == _ANSWER_TOOL:
                        answer = json.dumps(block["input"], ensure_ascii=False)
                    else:
                        calls.append(ToolCall(str(block["name"]), dict(block["input"])))
            return Reply(
                answer if answer is not None else "".join(text_parts), tuple(calls), self.model
            )
        except (KeyError, TypeError, ValueError):
            raise InferenceError("respuesta del servicio externo con formato inesperado") from None


def valid_ollama_url(raw: str) -> str | None:
    """``scheme://host:port`` of an Ollama server, or None when the value is unusable."""
    url = urlsplit(raw.strip())
    if url.scheme not in ("http", "https") or not url.hostname or url.path not in ("", "/"):
        return None
    if url.query or url.fragment or url.username or url.password:
        return None
    return f"{url.scheme}://{url.netloc}"


def valid_external_url(raw: str) -> str | None:
    """HTTPS only (the key travels in a header): normalised ``https://host[:port]`` or None.

    The host is lower-cased and the default port 443 dropped, so two spellings of the same
    destination give the same value (the stored key follows the destination, not the spelling)."""
    url = urlsplit(raw.strip())
    if url.scheme != "https" or not url.hostname or url.path not in ("", "/"):
        return None
    if url.query or url.fragment or url.username or url.password:
        return None
    try:
        port = url.port
    except ValueError:
        return None
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname  # hostname is lower-case
    return f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"


def backend_from(settings: Settings | None) -> Backend | None:
    """The configured backend, or None: AI off, no backend chosen, or an unusable URL or model.

    Needs ``ZTNMS_AI_ENABLED``, ``ZTNMS_AI_BACKEND=ollama``, ``ZTNMS_AI_OLLAMA_URL`` (scheme, host
    and port, nothing else) and ``ZTNMS_AI_MODEL``."""
    if settings is None or not settings.ai_enabled or not settings.ai_model:
        return None
    if settings.ai_backend != AIBackend.OLLAMA:
        return None
    base = valid_ollama_url(settings.ai_ollama_url)
    if base is None:
        return None
    return OllamaBackend(
        base,
        settings.ai_model,
        timeout_s=settings.ai_timeout_s,
        num_thread=settings.ai_num_thread,
    )
