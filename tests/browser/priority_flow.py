"""Chromium walk of «¿qué reviso primero y por qué?» over the SYNTHETIC MAC flapping alarm: one
first check with its reason and source, the rest folded and all citable, with the model and with
rules, on desktop and phone. The ``noguide`` phase REMOVES the synthetic guide: run it only on an
isolated copy.

    python3 priority_flow.py <url> <user> <password> <shots dir> with|noguide <alarm id>
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, PHASE, ALARM = sys.argv[1:7]
GUIDE = "SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante)"
FIRST, REST = "¿qué reviso primero y por qué?", "¿y las demás?"
FAILED: list[str] = []
ANSWERS: dict[str, str] = {}


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def wait(page, condition, seconds: float = 240) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        page.wait_for_timeout(250)
    return False


def flat(text: str) -> str:
    return " ".join(text.split())


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')


def open_chat(page, tap: bool = False) -> str:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    link = page.locator(f'tr[data-failure] a[data-ask][href*="falla={ALARM}"]')
    if not link.count():
        link = page.locator("tr[data-failure]", has_text="VLAN 300").locator("a[data-ask]")
    with page.expect_navigation():
        link.tap() if tap else link.click()
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1, 30), "chat ready")
    page.wait_for_timeout(600)
    if page.locator(".chat-turn").count():
        page.click("#chat-reset")
        page.wait_for_timeout(500)
    context = page.locator("#chat-context").inner_text()
    ok(f"#{ALARM}" in context, f"the alarm is selected: {flat(context)[:80]}")
    return context


def ask(page, question: str, mode: str):  # type: ignore[no-untyped-def]
    n = page.locator(".chat-turn").count()
    page.select_option("#chat-mode", mode)
    page.fill("#chat-question", question)
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == n + 1), f"answered: {question}")
    return page.locator(".chat-turn").nth(n)


def listed(turn) -> list[tuple[str, str]]:  # type: ignore[no-untyped-def]
    return [
        (x.get_attribute("data-check") or "", x.locator("a.chat-cite").get_attribute("href") or "")
        for x in turn.locator(".chat-first, .chat-checks li").all()
    ]


def first_view(turn, mode: str) -> None:  # type: ignore[no-untyped-def]
    top = turn.locator(".chat-first")
    ok(top.count() == 1 and top.is_visible(), f"{mode}: one «Revisa primero»")
    said = top.inner_text()
    ok("revisa primero" in said.casefold() and "Fuente:" in said, f"{mode}: action and source")
    ok(
        "Motivo (de la guía)" in said or "no da un motivo" in said,
        f"{mode}: the reason, or that there is none",
    )
    summary = turn.locator(".chat-others > summary")
    ok(summary.inner_text().strip() == "Ver las otras 3 comprobaciones", f"{mode}: the others")
    ok(not turn.locator(".chat-checks").is_visible(), f"{mode}: folded")


def walk(page) -> None:  # type: ignore[no-untyped-def]
    context = open_chat(page)
    orders = {}
    for mode in ("agent", "rules"):
        turn = ask(page, FIRST, mode)
        first_view(turn, mode)
        if mode == "agent":
            ok("llm:" in turn.inner_text(), "answered with the model")
            ANSWERS["ollama"] = turn.inner_text()
            print(f"----- Ollama\n{ANSWERS['ollama']}\n-----", flush=True)
            page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
            turn.screenshot(path=f"{SHOTS}/revisa-primero.png")
        else:
            ok("Motor: rules" in turn.inner_text(), "answered with rules")
            ok("Orden de la guía (sin modelo)" in turn.inner_text(), "the guide order, said")
            ANSWERS["reglas"] = turn.inner_text()
        turn.locator(".chat-others > summary").click()
        ok(turn.locator(".chat-checks li").count() == 3, f"{mode}: three more")
        ok(
            all(li.is_visible() for li in turn.locator(".chat-checks li").all()),
            f"{mode}: unfolded, all in sight",
        )
        orders[mode] = listed(turn)
        texts = " ".join(t for t, _ in orders[mode])
        ok(len({t for t, _ in orders[mode]}) == 4, f"{mode}: the four checks of the guide")
        ok("spanning tree" in texts and "broadcast" in texts, f"{mode}: spanning tree, broadcast")
        ok(all(h for _, h in orders[mode]), f"{mode}: each with its citation")
        if mode == "agent":
            page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
            turn.screenshot(path=f"{SHOTS}/revisa-primero-abierto.png")
        rest = ask(page, REST, mode)
        ok(page.locator("#chat-context").inner_text() == context, f"{mode}: same alarm kept")
        ok(rest.locator(".chat-checks").is_visible(), f"{mode}: «y las demás» shows them")
        ok({t for t, _ in listed(rest)} == {t for t, _ in orders[mode]}, f"{mode}: the same four")
        ANSWERS[f"{mode} · y las demás"] = rest.inner_text()
        page.click("#chat-reset")
        page.wait_for_timeout(500)
    for sentence, href in orders["agent"]:
        page.goto(BASE + href)
        ok(
            flat(sentence) in flat(page.locator("main").inner_text()),
            f"the cited page holds: {sentence[:50]}",
        )


def phone(browser) -> None:  # type: ignore[no-untyped-def]
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    sign_in(page)
    open_chat(page, tap=True)
    turn = ask(page, FIRST, "agent")
    first_view(turn, "phone")
    summary = turn.locator(".chat-others > summary")
    box = summary.bounding_box()
    ok(box is not None and box["height"] >= 43, "phone: a finger-sized control")
    summary.tap()
    ok(turn.locator(".chat-checks li").last.is_visible(), "phone: one tap opens them")
    fits = "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    ok(bool(page.evaluate(fits)), "phone: no horizontal overflow")
    page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
    turn.screenshot(path=f"{SHOTS}/revisa-primero-movil.png")
    context.close()


def noguide(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/documents")
    row = page.locator("tr", has_text=GUIDE)
    with page.expect_navigation():
        row.get_by_role("button").filter(has_text="orrar").first.click()
    ok(page.locator("tr", has_text=GUIDE).count() == 0, "the guide is gone (isolated copy)")
    context = open_chat(page)
    for mode in ("agent", "rules"):
        for question in (FIRST, REST):
            turn = ask(page, question, mode)
            said = turn.inner_text()
            ok(turn.locator(".chat-first, .chat-checks li").count() == 0, f"{mode}: no checks")
            ok("Falta orientación documental" in said, f"{mode}: says what is missing")
            ok("sztMacFlapping" in said, f"{mode}: the evidence stays")
            ANSWERS[f"sin guía · {mode} · {question}"] = said
        ok(page.locator("#chat-context").inner_text() == context, f"{mode}: same alarm")


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desk = chromium.new_page(viewport={"width": 1440, "height": 1000})
    problems: list[str] = []
    desk.on("pageerror", lambda e: problems.append(str(e)))
    desk.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    sign_in(desk)
    if PHASE == "with":
        walk(desk)
        phone(chromium)
    else:
        noguide(desk)
    ok(not problems, f"no JavaScript errors {problems[:3]}")
    chromium.close()
Path(f"{SHOTS}/respuestas-{PHASE}.json").write_text(
    json.dumps(ANSWERS, ensure_ascii=False, indent=1)
)
print(f"{len(FAILED)} failures")
sys.exit(1 if FAILED else 0)
