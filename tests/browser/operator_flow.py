"""The operator's round on one synthetic optical alarm (#382) and one MAC flapping alarm (#383):
what was measured and when, why there is no recent reading, which guide answers, the four
citations and the way back, how the text reads and copies; a device question, the OSPF fields,
a metric series with and without history and the shift handover. Desktop and phone.

    python operator_flow.py <url> <user> <password file> <shots dir> <series ok> <series short>

Needs the synthetic scenario of ``lab/diag`` and trap rules, plus two series with and without
history; run it on an isolated copy (it asks questions, which are audited).
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE, USER = sys.argv[1], sys.argv[2]
PASSWORD = Path(sys.argv[3]).read_text().strip()
SHOTS = Path(sys.argv[4])
ENOUGH, SHORT = sys.argv[5], sys.argv[6]
SIZES = {"escritorio": (1440, 900), "movil": (390, 844)}
FAILED: list[str] = []
TAG = ""


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + f"[{TAG}] {text}", flush=True)
    if not condition:
        FAILED.append(f"[{TAG}] {text}")


def shot(page: Page, name: str) -> None:
    page.screenshot(caret="initial", path=str(SHOTS / TAG / f"{name}.png"), full_page=True)


def fits(page: Page, what: str) -> None:
    over = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    ok(over <= 1, f"{what}: no horizontal overflow ({over}px)")


def turns(page: Page) -> int:
    return page.locator(".chat-turn").count()


def ask(page: Page, label: str) -> None:
    before = turns(page)
    page.fill("#chat-question", {"Las demás comprobaciones": "¿y las demás?"}.get(label, label))
    page.click("#chat-send")
    # the CSP forbids string predicates in wait_for_function: poll
    for _ in range(150):
        if turns(page) > before:
            return
        page.wait_for_timeout(200)
    ok(False, f"no answer to «{label}»")


def open_assistant(page: Page, alert: int) -> None:
    page.goto(f"{BASE}/m/alerting/alert/{alert}")
    page.click("#alert-ask")
    page.wait_for_selector("#chat-brief")


def reset(page: Page) -> None:
    page.click("#chat-reset")


def copied(page: Page, selector: str) -> str:
    """What the clipboard would get from selecting that block."""
    return str(
        page.evaluate(
            """sel => { const node = document.querySelector(sel);
                const range = document.createRange(); range.selectNodeContents(node);
                const chosen = window.getSelection(); chosen.removeAllRanges();
                chosen.addRange(range); const text = chosen.toString();
                chosen.removeAllRanges(); return text; }""",
            selector,
        )
    )


def optic(page: Page) -> None:
    open_assistant(page, 382)
    reset(page)
    ok("Alerta #382" in page.inner_text("#chat-scope"), "#382: the context is visible")
    brief = page.inner_text("#chat-brief")
    ok(bool(re.search(r"Última lectura\s+Potencia recibida -24\.3 dBm, 2026-11-27 13:01", brief)),
       "#382: what was measured and when")  # fmt: skip
    ok("El ítem está desactivado" in brief and "sin monitorear" in brief,
       "#382: why there is no recent reading")  # fmt: skip
    page.click("#chat-analyze")
    page.wait_for_selector("#chat-analysis .chat-guide", timeout=60000)
    used = page.inner_text("#chat-analysis .chat-guide")
    ok("Guía usada: SINTÉTICO — Guía de potencia óptica" in used, f"#382 analysis: {used}")
    ok("NE20E" in used and "NE40E-X8" in used, "#382 analysis: says the guide is another model's")
    shot(page, "382-analisis")
    ask(page, "¿Qué reviso primero?")
    answer = page.locator(".chat-turn").last
    guides = answer.locator(".chat-guide").all_inner_texts()
    ok(len(guides) == 1 and "potencia óptica" in guides[0], f"#382 rules: one guide {guides}")
    text = answer.inner_text()
    ok("Texto de guías cargadas" in text, "#382: documentation is labelled")
    answer.locator("details.chat-rest > summary").click()
    ok("Telemetría y registros guardados" in answer.inner_text(),
       "#382: telemetry is told apart")  # fmt: skip
    answer.locator("details.chat-others > summary").click()
    hrefs = answer.locator("a.chat-cite").evaluate_all("a => a.map(x => x.getAttribute('href'))")
    sources = {h.split("?")[0] for h in hrefs}
    ok(sources == {"/documents/74/pages/1"}, f"#382 sources: {sources}")
    fits(page, "#382 assistant")
    shot(page, "382-respuesta")


def flapping(page: Page) -> None:
    open_assistant(page, 383)
    reset(page)
    ok("Alerta #383" in page.inner_text("#chat-scope"), "#383: the context is visible")
    ask(page, "¿Qué reviso primero?")
    ask(page, "Las demás comprobaciones")
    ok(turns(page) == 2 and "Alerta #383" in page.inner_text("#chat-scope"),
       "#383: both questions keep the selection")  # fmt: skip
    last = ".chat-turn:last-child"
    cites = page.locator(f"{last} a.chat-cite")
    if not page.locator(f"{last} details.chat-others").evaluate("d => d.open"):
        page.click(f"{last} details.chat-others > summary")
    ok(cites.count() == 4, f"#383: four citations ({cites.count()})")
    checks = page.locator(f"{last} [data-check]").evaluate_all(
        "n => n.map(x => x.getAttribute('data-check'))"
    )
    clip = copied(page, f"{last} .chat-block:has(.chat-guide)")
    lines = [line.strip() for line in clip.splitlines() if line.strip()]
    ok(len(checks) == 4 and all(any(c.split(", porque")[0] in x for x in lines) for c in checks),
       "#383: the copied text carries the four checks")  # fmt: skip
    ok(not any(sum(c.split(", porque")[0] in x for c in checks) > 1 for x in lines),
       "#383: no two checks glued on one copied line")  # fmt: skip
    ok("undefined" not in clip and "null" not in clip, "#383: no stray words when copied")
    (SHOTS / TAG / "383-copiado.txt").write_text(clip)
    shot(page, "383-respuestas")
    for number in range(4):
        if not page.locator(f"{last} details.chat-others").evaluate("d => d.open"):
            page.click(f"{last} details.chat-others > summary")
        link = cites.nth(number)
        quoted = checks[number]
        link.click()
        page.wait_for_selector("#doc-back")
        body = " ".join(page.inner_text("pre.desc").split())
        marked = page.locator("pre.desc mark").count()
        ok("/documents/77/pages/1" in page.url and quoted in body and marked > 0,
           f"#383 citation {number + 1}: the page has the sentence, marked")  # fmt: skip
        ok(page.inner_text("#doc-back") == "← Volver a la alerta #383",
           f"#383 citation {number + 1}: offers the way back")  # fmt: skip
        ok("SINTÉTICO" in page.inner_text("h1"), "the synthetic document stays identified")
        if number == 0:
            fits(page, "cited page")
            shot(page, "383-cita")
        page.click("#doc-back")
        page.wait_for_selector(".chat-turn")
        back = "alerta=383" in page.url and "Alerta #383" in page.inner_text("#chat-scope")
        ok(back and turns(page) == 2, f"#383 citation {number + 1}: back with the conversation")
    open_assistant(page, 382)
    ok(turns(page) == 0, "#382 afterwards: the answers about #383 are not shown on it")
    ask(page, "¿Qué reviso primero?")
    link = page.locator(".chat-turn a.chat-cite").first.get_attribute("href") or ""
    ok(link.startswith("/documents/74/") and "MAC" not in page.inner_text("#chat-log"),
       "#382 afterwards: the sources changed")  # fmt: skip
    open_assistant(page, 383)
    page.wait_for_selector(".chat-turn")  # painted once the fragment settles
    ok(turns(page) == 2, "#383 afterwards: its two answers are still there")


def home(page: Page) -> None:
    page.goto(f"{BASE}/?falla=383#home-chat")
    page.wait_for_selector("#chat-brief")
    reset(page)
    ask(page, "¿Qué reviso primero?")
    page.locator(".chat-turn a.chat-cite").first.click()
    page.click("#doc-back")
    page.wait_for_selector(".chat-turn")
    ok("falla=383" in page.url and turns(page) == 1, "home: the way back returns to #383")


def device(page: Page) -> None:
    page.goto(f"{BASE}/inventory/nodes/866")
    page.click("#node-ask")
    page.wait_for_selector("#chat-form")
    reset(page)
    ok("SINTETICO-OPT-1" in page.inner_text("#chat-scope"), "device: the node is inherited")
    ask(page, "¿Cómo está este equipo?")
    answered = page.locator(".chat-turn").last.inner_text()
    ok("Alcance: Equipo SINTETICO-OPT-1" in answered, "device: answered about that node")
    ok(not re.search(r"\b(warning|active|critical)\b", answered), "device: no internal states")
    fits(page, "device assistant")
    shot(page, "equipo")
    page.goto(f"{BASE}/m/ai/assistant")
    page.wait_for_selector("#chat-form")
    reset(page)
    page.fill("#chat-question", "¿Qué ruta OSPF hay hacia el router destino?")
    page.click("#chat-send")
    page.wait_for_selector("#chat-needs input")
    ok(page.locator("#chat-needs input").count() == 2, "OSPF: its two fields appear when asked")
    ok(page.locator("#ai-advanced").count() == 0, "no detailed form on the assistant")
    ok(page.locator("input[name='item_id']").count() == 0, "no identifier has to be typed")
    shot(page, "asistente-ospf")


def anomalies(page: Page) -> None:
    page.goto(f"{BASE}/m/ai/")
    groups = page.locator("select[name='item'] optgroup").evaluate_all("g => g.map(x => x.label)")
    ok(bool(groups) and "zt-nms-self" not in groups, f"anomalies, network: {groups}")
    page.click("#anomaly-origin a:has-text('Internas')")
    groups = page.locator("select[name='item'] optgroup").evaluate_all("g => g.map(x => x.label)")
    ok(groups == ["zt-nms-self"], f"anomalies, internal: {groups}")
    for name, item, title in (("suficiente", ENOUGH, "Desviación detectada"),
                              ("insuficiente", SHORT, "Datos insuficientes")):  # fmt: skip
        page.goto(f"{BASE}/m/ai/?item={item}")
        result = page.inner_text("#anomaly-result")
        ok(title in result, f"anomaly {name}: {title}")
        (SHOTS / TAG / f"anomalia-{name}.txt").write_text(result)
        fits(page, f"anomaly {name}")
        shot(page, f"anomalia-{name}")


def handover(page: Page) -> None:
    page.goto(f"{BASE}/m/ai/briefing?horas=168")
    pending = page.inner_text("#briefing-pending")
    total = int(re.search(r"(\d+) alertas? abiertas?", pending)[1])  # type: ignore[index]
    listed = pending.count("Alerta de severidad")
    said = page.locator("#briefing-limits").all_inner_texts()
    ok(listed == min(total, 10) and (total <= 10 or "Se detallan" in " ".join(said)),
       f"handover: {total} counted, {listed} listed")  # fmt: skip
    body = page.inner_text("main")
    ok(not re.search(r"\b(unmonitored|warning|warn|acknowledged|\d+ info)\b", body),
       "handover: no internal state names")  # fmt: skip
    ok("Cambios de alarmas en las últimas 168 h" in body, "handover: changes of the period")
    opened = page.locator(".briefing-source a").count()
    ok(opened >= listed, "handover: every line opens its source")
    fits(page, "handover")
    shot(page, "turno-7d")
    page.click("#briefing-period a:has-text('Últimas 8 h')")
    ok("últimas 8 h" in page.inner_text("#briefing-range"), "handover: the period changes")
    shot(page, "turno-8h")


with sync_playwright() as p:
    browser = p.chromium.launch()
    for TAG, (width, height) in SIZES.items():
        (SHOTS / TAG).mkdir(parents=True, exist_ok=True)
        context = browser.new_context(viewport={"width": width, "height": height})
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
        for step in (optic, flapping, home, device, anomalies, handover):
            try:
                step(page)
            except Exception as exc:
                ok(False, f"{step.__name__} stopped: {str(exc)[:300]}")
                shot(page, f"error-{step.__name__}")
        ok(not errors, f"no browser errors: {errors[:3]}")
        context.close()
    browser.close()
print(f"{len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
