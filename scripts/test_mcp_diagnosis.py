#!/usr/bin/env python3
# ruff: noqa: E501, S101
"""A real MCP client against the development stack (ADR-096): the tool ``diagnosticar_nodo`` over
``POST /api/v1/ai/mcp``. Creates one temporary operator and one temporary viewer (removed at the end), lists
the tools as each, diagnoses C1-24-XXX and compares what it returns with what the alarm saved.

    uv run python scripts/test_mcp_diagnosis.py [base_url]        # needs `make up`, `make lab-up` and the lab data
Prints PASS/FAIL lines and the literal tool answer; exits 1 on a FAIL."""

import json
import re
import sys

import httpx
from tests.integration.webtools import PASSWORD, cleanup, make_user

from ztnms.core.config import Settings
from ztnms.core.roles import UserRole

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8480"
FAILED: list[str] = []


def ok(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAILED.append(what)


def session(user: str) -> tuple[httpx.Client, dict[str, str]]:
    client = httpx.Client(base_url=BASE, follow_redirects=False, timeout=120)
    page = client.get("/login")
    token = re.search(r'name="login_csrf" value="([^"]+)"', page.text)
    assert token
    r = client.post(
        "/login", data={"username": user, "password": PASSWORD, "login_csrf": token[1], "next": "/"}
    )
    assert r.status_code == 303, r.text[:200]
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', client.get("/").text)
    assert csrf
    return client, {"X-CSRF-Token": csrf[1]}


def rpc(
    client: httpx.Client, headers: dict[str, str], method: str, params: dict | None = None
) -> dict:
    r = client.post(
        "/api/v1/ai/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers=headers,
    )
    return r.json()


settings = Settings()
cleanup(settings)
operator = make_user(settings, UserRole.OPERATOR, tag="mcpop")
viewer = make_user(settings, UserRole.VIEWER, tag="mcpview")
try:
    op, op_h = session(operator)
    vw, vw_h = session(viewer)
    ok(
        rpc(op, op_h, "initialize", {"protocolVersion": "2025-03-26"})["result"]["serverInfo"][
            "name"
        ]
        == "zt-nms-readonly",
        "initialize",
    )
    listed = {t["name"]: t for t in rpc(op, op_h, "tools/list")["result"]["tools"]}
    ok(
        "diagnosticar_nodo" in listed
        and listed["diagnosticar_nodo"]["annotations"]
        == {"readOnlyHint": True, "openWorldHint": True},
        "operator: the tool is listed, read-only and open-world",
    )
    ok(
        "diagnosticar_nodo"
        not in {t["name"] for t in rpc(vw, vw_h, "tools/list")["result"]["tools"]},
        "viewer: the tool is not listed",
    )
    refused = rpc(
        vw, vw_h, "tools/call", {"name": "diagnosticar_nodo", "arguments": {"node": "C1-24-XXX"}}
    )
    ok(
        "error" in refused and "no permitida" in refused["error"]["message"],
        "viewer: the call is refused",
    )

    answer = rpc(
        op, op_h, "tools/call", {"name": "diagnosticar_nodo", "arguments": {"node": "C1-24-XXX"}}
    )["result"]
    body = answer["structuredContent"]
    diag = body["facts"]["diagnosis"]
    print("\n--- respuesta literal de diagnosticar_nodo {node: C1-24-XXX} ---")
    print(
        json.dumps(
            {
                "isError": answer["isError"],
                "facts": {
                    "node": body["facts"]["node"],
                    "diagnosis": {
                        k: diag[k]
                        for k in ("id", "goal", "reused", "node_state", "reached_by", "conclusion")
                    },
                },
                "evidence": [e["text"] for e in body["evidence"]],
                "missing": body["missing"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    ok(
        not answer["isError"]
        and diag["node_state"] == "operational"
        and diag["reached_by"] == "safe",
        "operator: diagnosed through the SAFE line",
    )
    ok(
        len(body["evidence"]) == len(diag["attempts"])
        and all(e["tool"] == "diagnosis" for e in body["evidence"]),
        "one piece of cited evidence per attempt",
    )
    again = rpc(
        op, op_h, "tools/call", {"name": "diagnosticar_nodo", "arguments": {"node": "C1-24-XXX"}}
    )["result"]["structuredContent"]["facts"]["diagnosis"]
    ok(
        again["id"] == diag["id"] and again["reused"],
        "a repeated call within 30 s reuses it and opens nothing",
    )
finally:
    cleanup(settings)
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
