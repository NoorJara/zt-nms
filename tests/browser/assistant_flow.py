"""The assistant screen on the SYNTHETIC alarms of the development fixtures, desktop and phone:
the question visible on entry, the device search by keyboard and touch (similar names, no result,
switching), the context an alarm brings and the three answers with «how it was obtained»: a guide
about the alarm (#383), a guide of another model (#382) and none that applies (#381). It only asks
questions (audited); the literal answers are written next to the screenshots.

    python assistant_flow.py <url> <user> <password file> <shots dir> rules|agent
"""

import sys
from functools import partial
from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

BASE, USER = sys.argv[1], sys.argv[2]
PASSWORD = Path(sys.argv[3]).read_text().strip()
SHOTS, ENGINE = Path(sys.argv[4]), sys.argv[5]
SIZES = {"escritorio": (1440, 900), "movil": (390, 844)}
QUESTION = "¿Qué reviso primero?"
CASES = {
    383: ("SINTÉTICO — Guía de MAC flapping", "Aplicabilidad sin confirmar"),
    382: ("SINTÉTICO — Guía de potencia óptica", "NE20E"),
    381: ("", ""),
}
FAILED: list[str] = []
TAG = ""


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + f"[{TAG}] {text}", flush=True)
    if not condition:
        FAILED.append(f"[{TAG}] {text}")


def until(page: Page, check, seconds: float = 30) -> bool:  # type: ignore[no-untyped-def]
    for _ in range(int(seconds * 5)):
        if check():
            return True
        page.wait_for_timeout(200)
    return False


def shot(page: Page, name: str, *, full: bool = True) -> None:
    page.screenshot(caret="initial", path=str(SHOTS / TAG / f"{name}.png"), full_page=full)


def fits(page: Page, what: str) -> None:
    over = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    ok(over <= 1, f"{what}: no horizontal overflow ({over}px)")


def enter(page: Page, query: str) -> None:
    page.goto(f"{BASE}/m/ai/assistant{query}")
    page.wait_for_selector("#chat-question")
    page.wait_for_timeout(500)


def question_in_sight(page: Page, what: str) -> None:
    box = page.locator("#chat-question").bounding_box()
    height = page.viewport_size["height"]  # type: ignore[index]
    seen = box is not None and box["y"] + box["height"] <= height and page.evaluate("scrollY") == 0
    ok(seen, f"{what}: the question is in sight on entry ({box and round(box['y'])} of {height})")


def options(page: Page, text: str) -> Locator:
    page.fill("#node-search", "")
    page.fill("#node-search", text)
    until(page, lambda: page.inner_text("#node-search-status") != "", 10)
    return page.locator('#node-results [role="option"]')


def search(page: Page, touch: bool) -> None:
    enter(page, "")
    question_in_sight(page, "no context")
    ok(page.locator("#ai-advanced").count() == 0, "no detailed query block")
    ok(page.locator("select[name='nodo']").count() == 0, "no long list of devices")
    ok("Pregunte como en el turno" in page.inner_text("main"), "the opening text stays")
    found = options(page, "sintetico-sw")
    names = found.all_inner_texts()
    ok(len(names) == 2 and "SW-1" in names[0] and "SW-2" in names[1], f"similar names: {names}")
    ok(page.get_attribute("#node-search", "aria-expanded") == "true", "list announced as open")
    fits(page, "search results")
    shot(page, "buscador-parecidos", full=False)
    ok(options(page, "equipo-inexistente").count() == 0, "no result: no option")
    ok("Ningún equipo coincide" in page.inner_text("#node-search-status"), "no result: said")
    shot(page, "buscador-sin-resultados", full=False)
    by_ip = options(page, "198.18.98")
    ok(by_ip.count() == 1 and "OPT-1" in by_ip.first.inner_text(), "by part of the address")
    page.press("#node-search", "Escape")
    ok(page.locator("#node-results").is_hidden(), "Escape closes the list")
    options(page, "sintetico-sw")
    page.press("#node-search", "ArrowDown")
    page.press("#node-search", "ArrowDown")
    active = page.get_attribute("#node-search", "aria-activedescendant") or ""
    ok("SW-2" in page.inner_text(f"#{active}"), "arrows move the active option")
    page.press("#node-search", "ArrowUp")
    with page.expect_navigation():
        page.press("#node-search", "Enter")
    page.wait_for_selector("#chat-question")
    ok("SINTETICO-SW-1" in page.inner_text("#chat-scope"), "Enter picks it: context shown")
    page.click("#chat-reset")
    page.select_option("#chat-mode", "rules")  # about the context, not the engine
    page.fill("#chat-question", "¿Cómo está este equipo?")
    page.click("#chat-send")
    ok(until(page, lambda: page.locator(".chat-turn").count() == 1), "asked about SW-1")
    ok("SINTETICO-SW-1" in page.locator(".chat-turn").last.inner_text(), "answer about SW-1")
    found = options(page, "SW-2")
    with page.expect_navigation():
        found.first.tap() if touch else found.first.click()
    page.wait_for_selector("#chat-question")
    page.wait_for_timeout(600)
    ok("SINTETICO-SW-2" in page.inner_text("#chat-scope"), "switched to SW-2")
    ok(page.locator(".chat-turn").count() == 0, "SW-1 answers are not shown on SW-2")
    shot(page, "equipo-sw2", full=False)
    with page.expect_navigation():
        page.click("#context-clear")
    page.wait_for_selector("#chat-question")
    ok(page.inner_text("#chat-scope") == "Toda la red", "the context is removed")


def context_from_alarm(page: Page) -> None:
    page.goto(f"{BASE}/m/alerting/alert/382")
    page.click("#alert-ask")
    page.wait_for_selector("#chat-question")
    page.wait_for_timeout(500)
    ok("Alerta #382" in page.inner_text("#chat-scope"), "from the alarm: its context")
    ok("SINTETICO-OPT-1" in page.inner_text("#context-node"), "from the alarm: its device")
    question_in_sight(page, "from an alarm")
    with page.expect_navigation():
        page.click("#context-keep-node")
    page.wait_for_selector("#chat-question")
    ok(page.inner_text("#chat-scope").startswith("Equipo SINTETICO-OPT-1"), "keeps the device")


def case(page: Page, alert: int) -> None:
    guide, applies = CASES[alert]
    enter(page, f"?alerta={alert}")
    page.click("#chat-reset")
    page.select_option("#chat-mode", ENGINE)
    page.fill("#chat-question", QUESTION)
    page.click("#chat-send")
    ok(until(page, lambda: page.locator(".chat-turn").count() == 1, 300), f"#{alert}: answered")
    turn = page.locator(".chat-turn").last
    short = turn.inner_text()
    (SHOTS / TAG / f"{alert}-respuesta.txt").write_text(short)
    ok(turn.locator("details.chat-rest").evaluate("d => d.open") is False, "the rest is folded")
    ok("Qué falta verificar" not in short, f"#{alert}: brief answer ({len(short)} characters)")
    if guide:
        first = turn.locator(".chat-first")
        ok(first.is_visible() and guide in turn.locator(".chat-guide").inner_text(),
           f"#{alert}: the first check and its guide are in sight")  # fmt: skip
    else:
        ok(turn.locator(".chat-docs-note").is_visible(), f"#{alert}: the gap is said in sight")
    clipped = page.eval_on_selector("#chat-log", "e => e.scrollHeight - e.clientHeight")
    ok(clipped <= 1, f"#{alert}: the answer is not clipped ({clipped}px)")
    shot(page, f"{alert}-respuesta")
    turn.locator("details.chat-how > summary").click()
    how = turn.locator("details.chat-how")
    said = how.inner_text()
    (SHOTS / TAG / f"{alert}-como.txt").write_text(said)
    ok("Hora del dato: 2026-" in said or "Sin hora guardada" in said, f"#{alert}: data and time")
    ok("Motor que respondió" in said, f"#{alert}: engine")
    if guide:
        ok(guide in said and applies in said, f"#{alert}: guide and applicability")
        ok("Por qué se eligió" in said and "no con las palabras de la pregunta" in said,
           f"#{alert}: reasons the system knows")  # fmt: skip
    else:
        ok(how.locator("a.chat-how-cite").count() == 0, f"#{alert}: no passage cited")
        ok("Falta orientación documental" in said, f"#{alert}: says no guide applies")
    if ENGINE == "rules":
        ok("sin modelo" in said, f"#{alert}: answered by rules")
    fits(page, f"#{alert} explanation")
    shot(page, f"{alert}-como")
    if guide:
        quote = " ".join(how.locator(".chat-how-quote").inner_text().split())
        with page.expect_navigation():
            how.locator("a.chat-how-cite").click()
        body = " ".join(page.inner_text("pre.desc").split())
        ok(quote in body, f"#{alert}: the cited page has the passage")
        page.click("#doc-back")
        page.wait_for_selector(".chat-turn")
        ok(f"alerta={alert}" in page.url, f"#{alert}: and leads back")


with sync_playwright() as p:
    browser = p.chromium.launch()
    for TAG, (width, height) in SIZES.items():
        (SHOTS / TAG).mkdir(parents=True, exist_ok=True)
        touch = TAG == "movil"
        context = browser.new_context(viewport={"width": width, "height": height}, has_touch=touch)
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        page.on(
            "console",
            lambda m, errors=errors: errors.append(m.text) if m.type == "error" else None,
        )
        page.goto(f"{BASE}/login")
        page.fill('input[name="username"]', USER)
        page.fill('input[name="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_load_state()
        steps = [partial(search, page, touch), partial(context_from_alarm, page)]
        steps += [partial(case, page, alert) for alert in CASES]
        for number, step in enumerate(steps):
            try:
                step()
            except Exception as exc:
                ok(False, f"step {number} stopped: {str(exc)[:300]}")
                shot(page, f"error-{number}")
        ok(not errors, f"no browser errors: {errors[:3]}")
        context.close()
    browser.close()
print(f"{len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
