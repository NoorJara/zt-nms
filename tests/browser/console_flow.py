# ruff: noqa: E501
"""Chromium walk of the SAFE console (ADR-094) over the simulated console server of the lab: the servers
page, the node's line, and «CPU del nodo X» in the home chat for the three lab nodes (right SSH line, right
Telnet line, a line wired to another device). Nothing is typed into a device: only the allowed read key.

    python3 console_flow.py <url> <user> <password> <shots dir>
"""

import re
import sys
import time

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SHOTS = sys.argv[1:5]
FAILED: list[str] = []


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


def ask(page: Page, question: str) -> str:
    page.goto(f"{BASE}/#home-chat")
    page.wait_for_selector("#chat-question")
    page.select_option("#chat-mode", "rules")
    before = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.click("#chat-send")
    end = time.time() + 90
    while time.time() < end and page.locator(".chat-turn").count() <= before:
        page.wait_for_timeout(300)
    page.wait_for_timeout(500)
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

        page.goto(f"{BASE}/m/cli/consoles")
        text = page.inner_text("main")
        ok("lab-consola-ssh" in text and "lab-consola-telnet" in text, f"[{label}] servers listed")
        ok(
            "7001 · C1-24-XXX" in text and "7002 · C2-07-YYY" in text,
            f"[{label}] lines listed with their node",
        )
        ok(no_overflow(page), f"[{label}] servers page: no horizontal scroll")
        page.screenshot(path=f"{SHOTS}/{label}-1-servidores.png", full_page=True)

        link = page.locator('a:has-text("7001 · C1-24-XXX")')
        with page.expect_navigation():
            link.click()
        text = page.inner_text("#consola")
        ok(
            "Línea 7001 de lab-consola-ssh" in re.sub(r"\s+", " ", text),
            f"[{label}] node page shows its line",
        )
        ok(no_overflow(page), f"[{label}] node page: no horizontal scroll")
        page.screenshot(path=f"{SHOTS}/{label}-2-nodo.png", full_page=True)

        for tag, question, needles, absent in (
            (
                "3-ssh",
                "CPU del nodo C1-24-XXX",
                ["17%", "consola SAFE", "línea 7001", "UTC", "display cpu-usage", "Confianza"],
                [],
            ),
            (
                "4-telnet",
                "CPU del nodo C2-07-YYY",
                ["7%", "línea 7002", "telnet", "show processes cpu"],
                [],
            ),
            (
                "5-equivocada",
                "CPU del nodo C3-99-ZZZ",
                ["no respondió como ese equipo", "C2-07-YYY", "No se envió ningún comando"],
                ["%"],
            ),
        ):
            said = ask(page, question)
            flat = re.sub(r"\s+", " ", said)
            ok(
                all(n.lower() in flat.lower() for n in needles),
                f"[{label}] «{question}»: {', '.join(needles)}",
            )
            for a in absent:
                head = flat.split("Confianza")[0]
                ok(
                    a not in head,
                    f"[{label}] «{question}»: no invented value ({a!r} absent from the answer)",
                )
            ok(no_overflow(page), f"[{label}] «{question}»: no horizontal scroll")
            page.screenshot(path=f"{SHOTS}/{label}-{tag}.png", full_page=True)
        ctx.close()
    ok(not errors, f"no console or page errors ({errors[:2]})")
    browser.close()
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
