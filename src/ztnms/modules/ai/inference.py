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


def _urllib_http(
    method: str, url: str, body: dict[str, Any] | None, timeout: float
) -> tuple[int, Any]:
    if not url.startswith(
        ("http://", "https://")
    ):  # backend_from already checked: defence in depth
        raise InferenceError("la URL del modelo debe ser http o https")
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a LAN service: no proxy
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


def backend_from(settings: Settings | None) -> Backend | None:
    """The configured backend, or None: AI off, no backend chosen, or an unusable URL or model.

    Needs ``ZTNMS_AI_ENABLED``, ``ZTNMS_AI_BACKEND=ollama``, ``ZTNMS_AI_OLLAMA_URL`` (scheme, host
    and port, nothing else) and ``ZTNMS_AI_MODEL``."""
    if settings is None or not settings.ai_enabled or not settings.ai_model:
        return None
    if settings.ai_backend != AIBackend.OLLAMA:
        return None
    url = urlsplit(settings.ai_ollama_url.strip())
    if url.scheme not in ("http", "https") or not url.hostname or url.path not in ("", "/"):
        return None
    if url.query or url.fragment or url.username or url.password:
        return None
    return OllamaBackend(
        f"{url.scheme}://{url.netloc}",
        settings.ai_model,
        timeout_s=settings.ai_timeout_s,
        num_thread=settings.ai_num_thread,
    )
