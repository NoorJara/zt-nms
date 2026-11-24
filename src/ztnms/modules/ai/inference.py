"""Inference backends of the assistant's agent (M15, ADR-081).

``Backend`` is the whole contract: one chat call that may return tool calls or JSON constrained by
a schema. :class:`OllamaBackend` talks to an Ollama server over HTTP; a dedicated GPU or an
external API is another class with the same two methods. Nothing here knows about zt-nms' data or
tools, and no failure of a backend may reach the rest of the product: callers get an
:class:`InferenceError` and fall back to the rule-based assistant.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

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


class OllamaBackend:
    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout_s: float = 120.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self._transport = transport

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self._transport)

    async def available(self) -> bool:
        try:
            async with self._client(3.0) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
            if resp.status_code != 200:
                return False
            names = {m.get("name") for m in resp.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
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
        if max_tokens:
            body["options"]["num_predict"] = max_tokens
        if tools:
            body["tools"] = tools
        if schema:
            body["format"] = schema
        try:
            async with self._client(self.timeout_s) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=body)
        except httpx.HTTPError as exc:
            raise InferenceError(f"el modelo no responde ({type(exc).__name__})") from None
        if resp.status_code == 404:
            raise InferenceError(f"el modelo «{self.model}» no está disponible en el servidor")
        if resp.status_code != 200:
            raise InferenceError(f"el servidor del modelo respondió {resp.status_code}")
        try:
            message = resp.json()["message"]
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
        f"{url.scheme}://{url.netloc}", settings.ai_model, timeout_s=settings.ai_timeout_s
    )
