# ruff: noqa: E501
"""Chromium walk of Stage 1 (ADR-095) in development: the node's page with its management IP and SAFE line, the
alarm with the diagnosis the worker made by itself, and the chat («CPU actual de …», «Diagnostica … ahora»).

    python3 diag_flow.py <url> <user> <password> <shots dir> <node id> <alert id> <wrong-line alert id> <no-route alert id>
Prints the literal answers of the chat to <shots dir>/chat-respuestas.txt.
"""

import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SHOTS, NODE, ALERT, WRONG, NONE = sys.argv[1:9]
FAILED: list[str] = []
ANSWERS: list[str] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def sign_in(page: Page) -> None:
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')


def no_overflow(page: Page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0


def flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def ask(page: Page, question: str) -> str:
    page.goto(f"{BASE}/#home-chat")
    page.wait_for_selector("#chat-question")
    page.select_option("#chat-mode", "rules")
    before = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.click("#chat-send")
    end = time.time() + 120
    while time.time() < end and page.locator(".chat-turn").count() <= before:
        page.wait_for_timeout(300)
    page.wait_for_timeout(600)
    return page.locator(".chat-turn").last.inner_text()


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors: list[str] = []
    for label, size, mobile in (
        ("1440", {"width": 1440, "height": 900}, False),
        ("390", {"width": 390, "height": 844}, True),
    ):
        ctx = browser.new_context(viewport=size, is_mobile=mobile, has_touch=mobile)
        page = ctx.new_page()
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        page.on(
            "console", lambda m, errors=errors: errors.append(m.text) if m.type == "error" else None
        )
        sign_in(page)

        page.goto(f"{BASE}/inventory/nodes/{NODE}#consola")
        card = flat(page.inner_text("#consola"))
        ok("172.31.10.104" in card, f"[{label}] ficha: management IP shown")
        ok(
            "172.31.10.120:2001" in card and "protocolo ssh" in card,
            f"[{label}] ficha: SAFE server, TCP port and protocol",
        )
        ok(
            "el prompt de la línea fue el de este nodo el" in card and "UTC" in card,
            f"[{label}] ficha: last identity verification shown",
        )
        ok(
            page.locator('#consola select[name="console_server_id"]').count() == 1
            and page.locator('#consola input[name="console_port"]').input_value() == "2001",
            f"[{label}] ficha: server and port are editable",
        )
        ok(no_overflow(page), f"[{label}] ficha: no horizontal scroll")
        page.screenshot(path=f"{SHOTS}/{label}-1-ficha.png", full_page=True)

        page.goto(f"{BASE}/m/alerting/alert/{ALERT}#diagnostico")
        conclusion = flat(page.inner_text("#diagnostico-conclusion"))
        ok(
            "respondió por consola SAFE" in conclusion
            and "UTC" in conclusion
            and "línea 2001" in conclusion,
            f"[{label}] alarm: conclusion with time and route",
        )
        table = flat(page.inner_text("#diagnostico-intentos"))
        ok(
            all(w in table for w in ("ICMP", "SNMP", "timeout", "consola SAFE", "ok")),
            f"[{label}] alarm: every attempt listed",
        )
        ok(
            "origen de la alarma: SNMP" in flat(page.inner_text("#diagnostico")),
            f"[{label}] alarm: origin SNMP",
        )
        ok(
            "No cierra esta alarma" in page.inner_text("#diagnostico"),
            f"[{label}] alarm: says it does not close the alarm",
        )
        ok(no_overflow(page), f"[{label}] alarm: no horizontal scroll")
        page.screenshot(path=f"{SHOTS}/{label}-2-alarma.png", full_page=True)
        page.goto(f"{BASE}/m/alerting/alert/{WRONG}#diagnostico")
        wrong = flat(page.inner_text("#diagnostico"))
        ok(
            "identity_mismatch" in wrong
            and "desconocido" in wrong
            and "no se envió ningún comando" in wrong,
            f"[{label}] wrong line: identity disagreement and unknown state",
        )
        page.screenshot(path=f"{SHOTS}/{label}-3-linea-equivocada.png", full_page=True)
        page.goto(f"{BASE}/m/alerting/alert/{NONE}#diagnostico")
        none = flat(page.inner_text("#diagnostico"))
        ok(
            "no_console" in none and "desconocido" in none,
            f"[{label}] every route down: attempts and unknown state",
        )
        page.screenshot(path=f"{SHOTS}/{label}-4-sin-vias.png", full_page=True)

        for tag, question, needles in (
            (
                "5-cpu",
                "CPU actual de C1-24-XXX",
                ["CPU 17%", "consola SAFE", "línea 2001", "UTC", "Confianza"],
            ),
            (
                "6-diagnostico",
                "Diagnostica C1-24-XXX ahora",
                [
                    "respondió por consola SAFE",
                    "Tiempo en servicio",
                    "interfaz de gestión",
                    "Intentos:",
                ],
            ),
        ):
            said = ask(page, question)
            if label == "1440":
                ANSWERS.append(f"> {question}\n{said}\n")
            ok(
                all(n.lower() in flat(said).lower() for n in needles),
                f"[{label}] chat «{question}»: {', '.join(needles)}",
            )
            ok(no_overflow(page), f"[{label}] chat «{question}»: no horizontal scroll")
            page.screenshot(path=f"{SHOTS}/{label}-{tag}.png", full_page=True)
        ctx.close()
    ok(not errors, f"no console or page errors ({errors[:2]})")
    browser.close()
Path(f"{SHOTS}/chat-respuestas.txt").write_text("\n".join(ANSWERS), encoding="utf-8")
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
