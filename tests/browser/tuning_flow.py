"""Chromium walk of the tuning route over the SYNTHETIC trap fixture: trap in words, its rule,
the alarm with its evidence and the home chat with the model. Traps are sent between phases with
``lab/traps/synthetic_fixture.py``; the synthetic guide is under ``lab/diag/``.

    python3 tuning_flow.py <url> <user> <password> <shots dir> <phase> <vlan> [guide file]

Phases: guide (upload it), rule (from a trap: open it, preview, save unchanged, activate),
below (no alarm yet), alarm (home, record, rule and receptions), chat, rest («¿qué reviso
primero?» then «¿y las demás?»), noguide (remove it, ask).
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, PHASE, VLAN = sys.argv[1:7]
GUIDE = "SINTÉTICO — Guía de MAC flapping (prueba, no es de un fabricante)"
RULE = "MAC flapping recurrente"
OID = "1.3.6.1.4.1.99999.7"
QUESTIONS = ("¿Qué pasó?", "¿Por qué se abrió?", "¿Qué reviso primero y por qué?")
FAILED: list[str] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def wait(page, condition, seconds: float = 30) -> bool:  # type: ignore[no-untyped-def]
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        page.wait_for_timeout(250)
    return False


def go(page, action) -> None:  # type: ignore[no-untyped-def]
    with page.expect_navigation():
        action()


def flat(text: str) -> str:
    return " ".join(text.split())


def alarm_row(page):  # type: ignore[no-untyped-def]
    return page.locator("tr[data-failure]", has_text=f"VLAN {VLAN}")


def trap_menu(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    page.click("#app-nav-toggle")
    page.locator("details.nav-group summary", has_text="Monitoreo").click()
    go(page, lambda: page.get_by_role("link", name="Alertas", exact=True).click())
    go(page, lambda: page.click("#tab-traps"))


def guide(page, path: str) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/documents")
    form = page.locator('form[action="/documents"]')
    form.locator('input[type="file"]').set_input_files(path)
    form.locator('input[name="title"]').fill(GUIDE)
    form.locator('input[name="tags"]').fill("sintetico")
    go(page, lambda: form.get_by_role("button", name="Subir").click())

    def done() -> bool:
        page.goto(f"{BASE}/documents")
        row = page.locator("tr", has_text=GUIDE)
        return row.count() == 1 and "extrayendo" not in row.inner_text()

    ok(wait(page, done, 90), "synthetic guide uploaded by the web and extracted")


def rule(page) -> None:  # type: ignore[no-untyped-def]
    trap_menu(page)
    mine = page.locator("#trap-list tbody tr", has_text="sztMacFlapping:")
    line = mine.filter(has_text="en SINTETICO-SW-1 ").first
    ok(line.count() == 1, "the list says what happened and where")
    go(page, lambda: line.locator("a[data-open-trap]").click())
    detail = page.locator("main").inner_text()
    ok("ZT-SINTETICO-TRAPS-MIB::sztMacFlapping" in detail, "symbol of the notification")
    ok("No es un ifIndex" in detail, "what the value 7 is, from the MIB")
    page.screenshot(path=f"{SHOTS}/trap-interpretado.png", full_page=True)
    go(page, lambda: page.locator("a.open-rule", has_text=RULE).click())
    form = page.locator("#trap-rule-form")
    grouped = [
        form.locator(f'input[name="row_{i}_label"]').input_value()
        for i in range(8)
        if form.locator(f'input[name="row_{i}_group"]').count()
        and form.locator(f'input[name="row_{i}_group"]').is_checked()
    ]
    ok(sorted(grouped) == ["MAC", "VLAN"], f"grouped by {grouped}")
    ok("ZT-SINTETICO-TRAPS-MIB::sztVlanId" in form.inner_text(), "fields named by the MIB")
    values = [form.locator(f'[name="{n}"]').input_value() for n in ("mode", "count", "window_min")]
    ok(values == ["count", "3", "5"], f"threshold and window: {values}")
    go(page, lambda: page.click("#rule-preview-button"))
    preview = page.locator("#rule-preview").inner_text()
    print(preview, flush=True)
    ok("coincidencias que cuentan" in preview, "matches reviewed before activating")
    page.screenshot(path=f"{SHOTS}/regla-vista-previa.png", full_page=True)
    go(page, lambda: page.click("#rule-save"))
    ok(page.locator("#rule-state").inner_text() == "inactiva", "saving leaves it inactive")
    go(page, lambda: page.click("#rule-switch"))
    ok(page.locator("#rule-state").inner_text() == "activa", "activated")


def below(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    ok(alarm_row(page).count() == 0, "two receptions: no alarm on the home page")
    trap_menu(page)
    rows = page.locator("#trap-list tbody tr", has_text=f"sztVlanId={VLAN} ")
    ok(rows.count() == 2, f"both stay as events ({rows.count()})")


def alarm(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    row = alarm_row(page)
    ok(row.count() == 1, "one alarm visible on the home page")
    go(page, lambda: row.get_by_role("link").filter(has_text=RULE).first.click())
    why = page.locator("#trap-why").inner_text()
    print(why, flush=True)
    ok("pide 3 traps" in why and "Se abrió con 3 recepciones" in why, "why it opened")
    ok(page.locator("#trap-count").inner_text() == "4", "the fourth updates the same alarm")
    proof = page.locator("#trap-evidence li")
    ok(proof.filter(has_text="contó para abrirla").count() == 3, "three receptions opened it")
    ok(proof.filter(has_text="posterior").count() == 1, "one came later")
    page.screenshot(path=f"{SHOTS}/alarma-evidencia.png", full_page=True)
    record = page.url
    go(page, lambda: proof.first.locator("a").click())
    ok("sztVlanId" in page.locator("main").inner_text(), "a reception opens")
    page.goto(record)
    go(page, lambda: page.locator("#trap-alarm h2 a").click())
    ok("lleguen 3 veces en 5 min" in page.locator("#rule-words").inner_text(), "the rule opens")
    Path(f"{SHOTS}/alarma.json").write_text(json.dumps({"url": record, "why": why}))


def ask(page, question: str):  # type: ignore[no-untyped-def]
    n = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.click("#chat-send")
    ok(
        wait(page, lambda: page.locator(".chat-turn").count() == n + 1, 240),
        f"answered: {question}",
    )
    turn = page.locator(".chat-turn").last
    print(f"----- {question}\n{turn.inner_text()}\n-----", flush=True)
    return turn


def open_chat(page) -> str:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    go(page, lambda: alarm_row(page).locator("a[data-ask]").click())
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1), "chat ready")
    page.wait_for_timeout(600)
    if page.locator(".chat-turn").count():
        page.click("#chat-reset")
        page.wait_for_timeout(500)
    ok(page.locator("#chat-mode").input_value() == "agent", "with the model")
    return page.locator("#chat-context").inner_text()


def links(turn, selector: str) -> list[tuple[str, str]]:  # type: ignore[no-untyped-def]
    return [(a.inner_text(), a.get_attribute("href") or "") for a in turn.locator(selector).all()]


def chat(page) -> None:  # type: ignore[no-untyped-def]
    context = open_chat(page)
    turns, answers = [], []
    for question in QUESTIONS:
        turn = ask(page, question)
        ok(page.locator("#chat-context").inner_text() == context, "same alarm kept")
        turns.append(page.locator(".chat-turn").nth(len(turns)))
        answers.append(turn.inner_text())
    heads = [t.locator(".chat-block h4").first.inner_text() for t in turns]
    ok(
        heads == ["Qué se observó", "Por qué se abrió", "Qué recomienda la documentación"],
        f"each question answered first: {heads}",
    )
    last = turns[2]
    ok("llm:" in answers[2], "the model ordered the checks")
    ok("solo una hipótesis" in answers[2], "a loop stays a hypothesis")
    page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
    page.locator("#home-chat").screenshot(path=f"{SHOTS}/chat-con-guia.png")
    seen = links(last, ".chat-observed a")
    meaning = [
        (li.evaluate("e => e.firstChild.textContent"), li.locator("a").get_attribute("href"))
        for li in last.locator(".chat-meaning li").all()
    ]
    why = links(last, ".chat-why a")
    checks = [
        (li.get_attribute("data-check"), li.locator("a.chat-cite").get_attribute("href"))
        for li in last.locator(".chat-first, .chat-checks li").all()
    ]
    ok(len(checks) >= 1 and len(meaning) >= 2 and len(why) == 1, "sources listed")

    def body(href: str) -> str:
        page.goto(BASE + href)
        return flat(page.locator("main").inner_text())

    for text, href in seen:
        if "/traps/event" in href:
            got = body(href)
            ok(
                "sztMacFlapping" in got and f"sztVlanId {VLAN}" in got,
                f"trap source holds the values: {text}",
            )
    for line, href in meaning:
        said = flat(line).split(". ", 1)[-1].split(": ", 1)[-1][:60]
        ok(said in body(href or ""), f"MIB source holds: {said}")
    ok("lleguen 3 veces en 5 min" in body(why[0][1]), "rule source holds the threshold")
    for sentence, href in checks:
        ok(flat(sentence or "") in body(href or ""), f"document holds: {flat(sentence or '')[:60]}")
    page.goto(BASE + (checks[0][1] or ""))
    page.screenshot(path=f"{SHOTS}/cita-documento.png", full_page=True)
    Path(f"{SHOTS}/respuestas.json").write_text(
        json.dumps(
            {
                "preguntas": QUESTIONS,
                "respuestas": answers,
                "fuentes": {"traps": seen, "mib": meaning, "regla": why, "documento": checks},
            },
            ensure_ascii=False,
            indent=1,
        )
    )


def rest(page) -> None:  # type: ignore[no-untyped-def]
    """«¿qué reviso primero?» and then «¿y las demás?» on the same alarm, model and rules."""
    context = open_chat(page)
    answers: dict[str, str] = {}
    cited: list[tuple[str, str]] = []
    for mode in ("agent", "rules"):
        page.select_option("#chat-mode", mode)
        first = ask(page, "¿qué reviso primero?")
        ok(first.locator(".chat-first").is_visible(), f"{mode}: «Revisa primero»")
        ok(not first.locator(".chat-checks").is_visible(), f"{mode}: the others folded")
        answers[f"{mode}: primero"] = first.inner_text()
        more = ask(page, "¿y las demás?")
        ok(page.locator("#chat-context").inner_text() == context, f"{mode}: same alarm kept")
        ok(
            f"Contexto: alerta #{context.split('#')[1].split()[0]}" in more.inner_text(),
            f"{mode}: answered about that alarm",
        )
        answers[f"{mode}: y las demás"] = more.inner_text()
        items = more.locator(".chat-first, .chat-checks li")
        ok(items.count() == 4, f"{mode}: four checks ({items.count()})")
        ok(all(x.is_visible() for x in items.all()), f"{mode}: all four in sight")
        listed = [
            (
                x.get_attribute("data-check") or "",
                x.locator("a.chat-cite").get_attribute("href") or "",
            )
            for x in items.all()
        ]
        ok(len({t for t, _ in listed}) == 4 and all(h for _, h in listed), f"{mode}: all cited")
        said = " ".join(t for t, _ in listed)
        ok("spanning tree" in said and "broadcast" in said, f"{mode}: spanning tree, broadcast")
        if mode == "agent":
            ok("llm:" in more.inner_text(), "answered with the model")
            page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
            page.locator("#home-chat").screenshot(path=f"{SHOTS}/chat-y-las-demas.png")
        cited = listed
    for sentence, href in cited:
        page.goto(BASE + href)
        ok(
            flat(sentence) in flat(page.locator("main").inner_text()),
            f"the cited page holds: {sentence[:50]}",
        )
    Path(f"{SHOTS}/respuestas-y-las-demas.json").write_text(
        json.dumps(answers, ensure_ascii=False, indent=1)
    )


def noguide(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/documents")
    row = page.locator("tr", has_text=GUIDE)
    page.on("dialog", lambda d: d.accept())
    go(page, lambda: row.get_by_role("button").filter(has_text="orrar").first.click())
    ok(page.locator("tr", has_text=GUIDE).count() == 0, "synthetic guide removed by the web")
    open_chat(page)
    answers = []
    for question in QUESTIONS:
        turn = ask(page, question)
        answers.append(turn.inner_text())
    last = answers[2]
    ok(GUIDE not in last, "no citation of the removed guide")
    ok(turn.locator(".chat-first, .chat-checks li").count() == 0, "no check without a source")
    ok("No hay documentación" in last, "said plainly")
    ok("sztMacFlapping" in last and "pide 3 traps" in last, "the evidence stays")
    ok("solo una hipótesis" in last, "a loop stays a hypothesis")
    page.eval_on_selector("#chat-log", "e => { e.style.maxHeight = 'none'; }")
    page.locator("#home-chat").screenshot(path=f"{SHOTS}/chat-sin-guia.png")
    Path(f"{SHOTS}/respuestas-sin-guia.json").write_text(
        json.dumps({"preguntas": QUESTIONS, "respuestas": answers}, ensure_ascii=False, indent=1)
    )


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desk = chromium.new_page(viewport={"width": 1440, "height": 1000})
    problems: list[str] = []
    desk.on("pageerror", lambda e: problems.append(str(e)))
    desk.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    desk.goto(f"{BASE}/login")
    desk.fill('input[name="username"]', USER)
    desk.fill('input[name="password"]', PASSWORD)
    go(desk, lambda: desk.click('button[type="submit"]'))
    if PHASE == "guide":
        guide(desk, sys.argv[7])
    else:
        {
            "rule": rule,
            "below": below,
            "alarm": alarm,
            "chat": chat,
            "rest": rest,
            "noguide": noguide,
        }[PHASE](desk)
    ok(not problems, f"no JavaScript errors {problems[:3]}")
    chromium.close()
print(f"{len(FAILED)} failures")
sys.exit(1 if FAILED else 0)
