"""Chromium walk of the alarm diagnosis in the home chat, with the model, over the SYNTHETIC
optical fixture (``lab/diag/synthetic_optics.py``). Run ``with`` after ``doc-add`` and ``without``
after ``doc-remove``.

    python3 diagnosis_flow.py <url> <user> <password> <shots dir> with|without
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, PHASE = sys.argv[1:6]
FIRST, SECOND = "¿qué pasó?", "¿qué reviso primero y por qué?"
DOC = "SINTÉTICO — Guía de potencia óptica"
FAILED: list[str] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def wait(page, condition, seconds: float = 200) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        page.wait_for_timeout(250)
    return False


def ask(page, question: str):  # type: ignore[no-untyped-def]
    n = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == n + 1), f"answered: {question}")
    turn = page.locator(".chat-turn").last
    print(f"----- {question}\n{turn.inner_text()}\n-----", flush=True)
    return turn


def shot(page, name: str) -> None:  # type: ignore[no-untyped-def]
    page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
    page.locator("#home-chat").screenshot(path=f"{SHOTS}/{name}.png", caret="initial")
    page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = ''; }")


def walk(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    row = page.locator("tr[data-failure]", has_text="Potencia óptica recibida baja")
    ok(row.count() == 1, "the optical alarm is on the home page")
    with page.expect_navigation():
        row.locator("a[data-ask]").click()
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1, 30), "chat ready")
    page.wait_for_timeout(600)
    context = page.locator("#chat-context").inner_text()
    ok("Preguntando por" in context and "Potencia óptica" in context, context)
    ok(page.locator("#chat-mode").input_value() == "agent", "the model is the default engine")

    first = ask(page, FIRST)
    text = first.inner_text()
    ok(all(x in text for x in ("Qué se observó", "-24.3 dBm", "no es reciente")), "observed")
    ok("no se puede afirmar el estado actual" in text, "open alarm is not the current state")
    ok(
        first.locator(".chat-block h4").first.inner_text() == "Qué se observó",
        "what happened: the observation first",
    )
    second = ask(page, SECOND)
    text = second.inner_text()
    ok(
        second.locator(".chat-block h4").first.inner_text() == "Qué recomienda la documentación",
        "what to check: the recommendations first",
    )
    ok(page.locator("#chat-context").inner_text() == context, "same alarm, not selected again")
    if PHASE == "with":
        ok("llm:" in text, "answered with the model")
    else:
        ok("Motor: rules" in text, "no fragment to order: the model is not called")
    checks = second.locator(".chat-first, .chat-checks li")
    cites = second.locator(".chat-first a.chat-cite, .chat-checks a.chat-cite")
    if PHASE == "without":
        ok(DOC not in text, "no citation of the synthetic document")
        ok("lectura nueva" not in text and checks.count() == 0, "its recommendation is gone")
        ok("No hay documentación" in text, "said plainly")
        ok("-24.3 dBm" in text, "the operational evidence stays")
        shot(page, "chat-sin-documento")
        return
    ok(checks.count() >= 1 and cites.count() == checks.count(), "every check has its citation")
    ok(DOC in text and "NE20E" in text and "NE40E-X8" in text, "other model: limit stated")
    listed = " ".join(checks.evaluate_all("all => all.map(x => x.dataset.check)"))
    ok("BGP" not in listed, "only the pertinent section")
    shot(page, "chat-con-documento")
    quoted = checks.first.get_attribute("data-check") or ""
    cite = cites.first.inner_text()
    with page.expect_navigation():
        cites.first.click()
    body = " ".join(page.locator("body").inner_text().split())
    ok(" ".join(quoted.split()) in body, f"the cited page holds the sentence: {cite}")
    page.screenshot(path=f"{SHOTS}/cita-abierta.png", full_page=True, caret="initial")
    Path(f"{SHOTS}/cita.json").write_text(
        json.dumps({"frase": quoted, "cita": cite, "url": page.url}, ensure_ascii=False)
    )
    page.go_back()
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 2, 30), "conversation kept")


def phone(browser) -> None:  # type: ignore[no-untyped-def]
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    sign_in(page)
    page.goto(f"{BASE}/")
    row = page.locator("tr[data-failure]", has_text="Potencia óptica recibida baja")
    with page.expect_navigation():
        row.locator("a[data-ask]").tap()
    wait(page, lambda: page.locator("#chat-form").count() == 1, 30)
    page.wait_for_timeout(600)
    ask(page, SECOND)
    fits = "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    ok(bool(page.evaluate(fits)), "phone: no horizontal overflow")
    shot(page, "chat-movil")
    context.close()


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desk = chromium.new_page(viewport={"width": 1440, "height": 1000})
    problems: list[str] = []
    desk.on("pageerror", lambda e: problems.append(str(e)))
    desk.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    sign_in(desk)
    walk(desk)
    ok(not problems, f"desktop: no JavaScript errors {problems[:3]}")
    if PHASE == "with":
        phone(chromium)
    chromium.close()
print(f"{len(FAILED)} failures")
sys.exit(1 if FAILED else 0)
