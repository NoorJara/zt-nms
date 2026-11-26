"""The Anthropic backend against the REAL API. Skipped without a key.

Run it once there is a test key (never a production one; a handful of tiny requests):

    ZTNMS_TEST_ANTHROPIC_KEY=sk-ant-... ZTNMS_TEST_ANTHROPIC_MODEL=<model id> \\
        uv run pytest tests/integration/test_ai_anthropic_live.py -v

It settles the three risks recorded in ADR-081 (addendum):
  1. a final call with a forced ``tool_choice`` while the history holds ``tool_use`` /
     ``tool_result`` blocks of tools that call does not declare;
  2. no ``temperature`` is sent: the chosen model must accept that;
  3. a corporate proxy: ``HTTPS_PROXY`` is honoured for the external API (set it to try it).
"""

from __future__ import annotations

import json
import os

import pytest

from ztnms.modules.ai.agent import ANSWER_SCHEMA
from ztnms.modules.ai.inference import ANTHROPIC_URL, AnthropicBackend

KEY = os.environ.get("ZTNMS_TEST_ANTHROPIC_KEY", "")
MODEL = os.environ.get("ZTNMS_TEST_ANTHROPIC_MODEL", "")
URL = os.environ.get("ZTNMS_TEST_ANTHROPIC_URL", ANTHROPIC_URL)

pytestmark = pytest.mark.skipif(
    not (KEY and MODEL), reason="needs ZTNMS_TEST_ANTHROPIC_KEY and ZTNMS_TEST_ANTHROPIC_MODEL"
)

TOOL = {
    "type": "function",
    "function": {
        "name": "node_status",
        "description": "Estado de un nodo por id.",
        "parameters": {
            "type": "object",
            "properties": {"node": {"type": "string"}},
            "required": ["node"],
            "additionalProperties": False,
        },
    },
}


def backend() -> AnthropicBackend:
    return AnthropicBackend(URL, MODEL, KEY, timeout_s=60)


async def test_the_key_and_the_model_are_accepted() -> None:
    assert await backend().available()


async def test_a_plain_turn_without_temperature_is_accepted() -> None:  # risk 2
    reply = await backend().chat([{"role": "user", "content": "Responde solo: ok"}], max_tokens=20)
    assert reply.content.strip()


async def test_the_model_can_ask_for_a_tool() -> None:
    reply = await backend().chat(
        [
            {"role": "system", "content": "Usa las herramientas antes de responder."},
            {"role": "user", "content": "¿Cómo está el nodo 5?"},
        ],
        tools=[TOOL],
        max_tokens=200,
    )
    assert [c.name for c in reply.tool_calls] == ["node_status"]


async def test_forced_final_answer_after_a_tool_round() -> None:  # risk 1
    history = [
        {"role": "system", "content": "Responde solo con evidencia citada."},
        {"role": "user", "content": "¿Cómo está el nodo 5?"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "node_status", "arguments": {"node": "5"}}}],
        },
        {
            "role": "tool",
            "tool_name": "node_status",
            "content": "E1 (observed, hace 20 s) El nodo 5 responde a SNMP.",
        },
        {"role": "user", "content": "Da la respuesta final con el formato pedido."},
    ]
    reply = await backend().chat(history, schema=ANSWER_SCHEMA, max_tokens=600)
    answer = json.loads(reply.content)
    assert isinstance(answer["claims"], list)
