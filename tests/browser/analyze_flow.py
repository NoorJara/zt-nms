"""Chromium walk of «Analizar con IA» on the home page, counting the calls that reach the model.

The web under test talks to the model through a test relay whose control port tells how many chat
calls it forwarded and can switch it off. SYNTHETIC node, trap and guide data.

    python3 analyze_flow.py <url> <user> <password> <shots> <relay control url> <node> <trap>
    python3 analyze_flow.py <url> <user> <password> <shots> - <node> <trap>   # no model set
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, RELAY, NODE, TRAP = sys.argv[1:8]
FAILED: list[str] = []
SAID: dict[str, object] = {}
COUNTS: list[tuple[str, int, int]] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def wait(page, condition, seconds: float = 300) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        page.wait_for_timeout(250)
    return False


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')


def pick(page, alarm: str) -> None:  # type: ignore[no-untyped-def]
    with page.expect_navigation():
        page.locator(f'a[data-ask="{alarm}"]').click()
    page.wait_for_selector(f'#chat-brief[data-alert="{alarm}"]')
    page.wait_for_timeout(900)


def card(page, name: str) -> None:  # type: ignore[no-untyped-def]
    page.locator("#chat-brief").screenshot(path=f"{SHOTS}/{name}.png", caret="initial")


def relay(page, path: str = "/count") -> dict[str, int]:  # type: ignore[no-untyped-def]
    return page.request.get(RELAY + path).json()


class Counter:
    """Model calls one action made, as seen by the relay."""

    def __init__(self, page) -> None:  # type: ignore[no-untyped-def]
        self.page = page
        self.last = relay(page)

    def after(self, action: str, forwarded: int, refused: int = 0) -> None:
        self.page.wait_for_timeout(700)
        now = relay(self.page)
        made = now["forwarded"] - self.last["forwarded"]
        lost = now["refused"] - self.last["refused"]
        self.last = now
        COUNTS.append((action, made, lost))
        ok(
            (made, lost) == (forwarded, refused),
            f"calls — {action}: {made} reached the model, {lost} refused",
        )


def analyze(page, alarm: str, shot: str | None = None):  # type: ignore[no-untyped-def]
    page.click("#chat-analyze")
    status = page.locator("#chat-analyze-status")
    ok(
        wait(page, lambda: f"Analizando la alerta #{alarm}" in status.inner_text(), 10),
        f"#{alarm}: the progress is shown",
    )
    ok(page.locator("#chat-analyze").is_disabled(), "the button waits")
    ok(page.locator('#chat-brief [data-line="what"]').count() == 1, "the summary stays")
    if shot:
        page.wait_for_timeout(1500)
        card(page, shot)
    ok(wait(page, lambda: not page.locator("#chat-analyze").is_disabled()), "finished")
    return page.locator("#chat-analysis .chat-ai")


def check_analysis(page, alarm: str):  # type: ignore[no-untyped-def]
    found = page.locator("#chat-analysis .chat-ai")
    ok(found.count() == 1, f"#{alarm}: one analysis under the summary")
    text = found.inner_text()
    for title in ("Análisis con IA", "Motor: ollama", "analizado ", "datos utilizados: del "):
        ok(title in text, f"#{alarm}: shows «{title.strip()}»")
    for title in ("Qué muestra la evidencia", "Qué sigue incierto", "Qué revisaría primero"):
        ok(title in text, f"#{alarm}: «{title}»")
    sentences = found.locator("ul.chat-said li")
    cited = [sentences.nth(i).locator("a.chat-ref").count() for i in range(sentences.count())]
    ok(bool(cited) and min(cited) >= 1, f"#{alarm}: every sentence links its evidence: {cited}")
    hrefs = set(found.locator("a").evaluate_all("a => a.map(x => x.getAttribute('href'))"))
    bad = [h for h in hrefs if page.request.get(BASE + h).status != 200]
    ok(bool(hrefs) and not bad, f"#{alarm}: {len(hrefs)} links open; broken: {bad}")
    summary = page.locator('#chat-brief [data-line="what"]').bounding_box()
    ok(summary["y"] < found.bounding_box()["y"], "the summary above, the analysis below")
    return text


def desk(browser) -> None:  # type: ignore[no-untyped-def]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    sign_in(page)
    relay(page, "/off")
    page.goto(f"{BASE}/")
    calls = Counter(page)

    pick(page, NODE)
    calls.after(f"pick #{NODE}", 0)
    ok("Resumen con datos guardados" in page.locator("#chat-brief").inner_text(), "labelled")
    ok(page.locator("#chat-analysis .chat-ai").count() == 0, "no analysis before asking")
    SAID["resumen"] = page.locator("#chat-brief").inner_text()
    card(page, f"1-resumen-{NODE}")

    # the model fails: the summary stays and it can be retried
    analyze(page, NODE)
    calls.after("analyze with the model down", 0, 1)
    status = page.locator("#chat-analyze-status").inner_text()
    SAID["fallo"] = status
    ok("No se pudo analizar" in status and "El resumen sigue" in status, status)
    ok(page.locator("#chat-analyze").inner_text() == "Reintentar el análisis", "retry offered")
    ok(page.locator('#chat-brief [data-line="poll"]').count() == 1, "the summary stays")
    card(page, f"2-fallo-{NODE}")

    relay(page, "/on")
    calls = Counter(page)
    analyze(page, NODE, f"3-progreso-{NODE}")
    calls.after("retry: analyze", 1)
    SAID["analisis_" + NODE] = check_analysis(page, NODE)
    card(page, f"4-analisis-{NODE}")
    page.locator("#chat-analysis").evaluate("e => e.scrollIntoView({block: 'start'})")
    page.screenshot(path=f"{SHOTS}/4-pantalla-{NODE}.png", caret="initial")
    kept = page.locator("#chat-analysis .chat-ai").inner_text()

    def same(action: str) -> None:
        calls.after(action, 0)
        shown = page.locator("#chat-analysis .chat-ai")
        ok(shown.count() == 1 and shown.inner_text() == kept, f"{action}: the same answer")

    with page.expect_response(lambda r: "/ui/home/failures" in r.url, timeout=45000):
        pass
    same("30 s refresh")
    page.reload()
    page.wait_for_selector("#chat-analysis .chat-ai")
    same("reload")
    pick(page, NODE)
    same("same row again")

    for n, question in enumerate(("¿qué reviso primero?", "¿cuándo respondió por última vez?"), 1):
        turns = page.locator(".chat-turn")
        page.fill("#chat-question", question)
        page.click("#chat-send")
        ok(wait(page, lambda n=n: page.locator(".chat-turn").count() == n), question)
        turn = turns.last.inner_text()
        SAID[f"repregunta_{n}"] = turn
        ok(f"Alerta #{NODE} " in turn, f"the follow-up stays on #{NODE}: {question}")
        # without a guide there is nothing to order: no call for «what to check»
        calls.after(f"follow-up «{question}»", 0 if n == 1 else 1)

    pick(page, TRAP)
    calls.after(f"pick #{TRAP}", 0)
    ok(page.locator("#chat-analysis .chat-ai").count() == 0, "the other alarm starts without it")
    ok(page.locator(".chat-turn").count() == 0, "nor its follow-ups")
    SAID["resumen_" + TRAP] = page.locator("#chat-brief").inner_text()
    analyze(page, TRAP)
    calls.after(f"analyze #{TRAP}", 1)
    text = check_analysis(page, TRAP)
    SAID["analisis_" + TRAP] = text
    ok("MAC flapping" in text and "sysUpTime" not in text, "its own evidence and guide")
    ok("potencia óptica" not in text.lower(), "no other guide")
    card(page, f"5-analisis-{TRAP}")
    page.fill("#chat-question", "¿qué reviso primero?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1), "its follow-up")
    ok(f"Alerta #{TRAP} " in page.locator(".chat-turn").inner_text(), "stays on its alarm")
    calls.after(f"follow-up on #{TRAP} (orders the guide)", 1)
    pick(page, NODE)
    calls.after(f"back to #{NODE}", 0)
    ok(page.locator("#chat-analysis .chat-ai").count() == 1, "its analysis is back")
    ok("MAC flapping" not in page.locator("#chat-analysis").inner_text(), "and only its own")
    ok(not [e for e in errors if "Failed to load resource" not in e], f"console: {errors}")
    page.close()

    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    phone = context.new_page()
    sign_in(phone)
    phone.goto(f"{BASE}/")
    calls = Counter(phone)
    with phone.expect_navigation():
        phone.locator(f'a[data-ask="{NODE}"]').tap()
    phone.wait_for_selector("#chat-analyze")
    phone.wait_for_timeout(900)
    phone.tap("#chat-analyze")
    ok(wait(phone, lambda: phone.locator("#chat-analysis .chat-ai").count() == 1), "phone")
    calls.after("phone: analyze", 1)
    fits = "() => document.documentElement.scrollWidth <= window.innerWidth + 1"
    ok(bool(phone.evaluate(fits)), "phone: no horizontal overflow")
    card(phone, f"6-movil-{NODE}")
    context.close()


def without_model(browser) -> None:  # type: ignore[no-untyped-def]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if "/ai/analyze" in r.url else None)
    sign_in(page)
    for alarm in (NODE, TRAP):
        page.goto(f"{BASE}/")
        pick(page, alarm)
        text = page.locator("#chat-brief").inner_text()
        ok("Resumen con datos guardados" in text, f"#{alarm}: the summary without a model")
        ok(page.locator("#chat-analyze").count() == 0, "no button")
        ok("No hay un modelo configurado" in text, "said plainly")
        card(page, f"7-sin-modelo-{alarm}")
    ok(not posts, "nothing asked")
    page.close()


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    (without_model if RELAY == "-" else desk)(chromium)
    chromium.close()
SAID["invocaciones"] = COUNTS
name = "sin-modelo" if RELAY == "-" else "con-modelo"
Path(f"{SHOTS}/{name}.json").write_text(json.dumps(SAID, ensure_ascii=False, indent=1))
for row in COUNTS:
    print("CALLS", row)
print(f"{len(FAILED)} failure(s)")
sys.exit(1 if FAILED else 0)
