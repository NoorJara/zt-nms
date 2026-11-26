"""Chromium walk of the operator's trap rules over the SYNTHETIC fixture, in phases (traps are
sent between them with ``lab/traps/synthetic_fixture.py``).

    python3 trap_rules_flow.py <url> <user> <password> <shots dir> create|below|alarm|recovered
"""

import re
import sys
import time

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS, PHASE = sys.argv[1:6]
OID = "1.3.6.1.4.1.99999.7"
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
        page.wait_for_timeout(200)
    return False


def no_overflow(page) -> bool:  # type: ignore[no-untyped-def]
    return bool(
        page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
    )


def go(page, action) -> None:  # type: ignore[no-untyped-def]
    with page.expect_navigation():
        action()


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    go(page, lambda: page.click('button[type="submit"]'))


def row_of(page, oid: str) -> int:  # type: ignore[no-untyped-def]
    for i in range(14):
        field = page.locator(f'input[name="row_{i}_oid"]')
        if field.count() and field.input_value() == oid:
            return i
    raise AssertionError(f"no row for {oid}")


def ask(page, question: str):  # type: ignore[no-untyped-def]
    n = page.locator(".chat-turn").count()
    page.fill("#chat-question", question)
    page.select_option("#chat-mode", "rules")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == n + 1, 60), f"answered: {question}")
    return page.locator(".chat-turn").last


def create(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    page.click("#app-nav-toggle")
    page.locator("details.nav-group summary", has_text="Monitoreo").click()
    go(page, lambda: page.get_by_role("link", name="Alertas", exact=True).click())
    ok(
        page.locator("a", has_text="Loops L2").filter(has_text=re.compile("^Loops L2$")).count()
        == 0,
        "the dedicated «Loops L2» entry is gone",
    )
    go(page, lambda: page.click("#tab-traps"))
    ok(page.locator("a", has_text="Correlación de loops L2").count() == 1, "M17 reachable")
    go(page, lambda: page.locator("a[data-open-trap]").first.click())
    table = page.locator("#trap-varbinds").inner_text()
    ok(
        all(x in table for x in (f"{OID}.1", f"{OID}.2", "Integer", "OctetString")),
        "varbinds with OID, type and value",
    )
    ok("SINTETICO-SW-1" in page.locator("#trap-detail").inner_text(), "equipment and site")
    go(page, lambda: page.click("#rule-from-trap"))
    page.fill('input[name="name"]', "MAC flapping recurrente")
    page.fill('input[name="family"]', "MAC flapping")
    page.select_option('select[name="severity"]', "critical")
    mac = row_of(page, f"{OID}.2")
    vlan = row_of(page, f"{OID}.1")
    hidden = page.locator(f'select[name="row_{mac}_op"] option[value="gt"]').evaluate(
        "o => o.disabled"
    )
    ok(hidden, "a MAC field offers no numeric operator")
    for i, label in ((vlan, "VLAN"), (mac, "MAC")):
        page.check(f'input[name="row_{i}_group"]')
        page.fill(f'input[name="row_{i}_label"]', label)
    page.select_option("#rule-mode", "count")
    ok(page.locator('input[name="thr_value"]').is_hidden(), "threshold fields follow the mode")
    page.fill('input[name="count"]', "3")
    page.fill('input[name="window_min"]', "5")
    page.fill('input[name="recovery_oid"]', f"{OID}.0.2")
    go(page, lambda: page.click("#rule-preview-button"))
    preview = page.locator("#rule-preview").inner_text()
    ok("no alcanzan el umbral" in preview, "preview: below the threshold")
    ok("equipo + VLAN + MAC" in page.locator("#rule-words").inner_text(), "plain words")
    page.screenshot(path=f"{SHOTS}/regla-editor-vista-previa.png", full_page=True, caret="initial")
    go(page, lambda: page.click("#rule-save"))
    ok(page.locator("#rule-state").inner_text() == "inactiva", "saved inactive")
    go(page, lambda: page.click("#rule-switch"))
    ok(page.locator("#rule-state").inner_text() == "activa", "activated explicitly")
    page.goto(f"{BASE}/m/alerting/trap-rules/new")
    ok(page.locator("#trap-rule-form").count() == 1, "a manual rule can be defined")
    ok(no_overflow(page), "editor: no horizontal overflow")


def alarms_on_home(page) -> int:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    return page.locator("tr[data-failure]", has_text="MAC flapping recurrente").count()


def below(page) -> None:  # type: ignore[no-untyped-def]
    ok(alarms_on_home(page) == 0, "two receptions: no alarm on the home page")
    wait(page, lambda: page.locator("#chat-form").count() == 1)
    turn = ask(page, "¿Llegaron traps de MAC flapping en la última hora?")
    text = turn.inner_text()
    ok(
        "traps recibidos de MAC flapping" in text and "alarmas abiertas: 0" in text,
        "chat: traps arrived, no alarm",
    )
    ok(
        "no alcanzó" in text or "ninguna incidencia alcanzó el umbral" in text,
        "chat explains the threshold",
    )


def alarm(page) -> None:  # type: ignore[no-untyped-def]
    ok(alarms_on_home(page) == 1, "the third reception opened ONE alarm, the fourth updated it")
    wait(page, lambda: page.locator("#chat-form").count() == 1)
    page.click("#chat-reset")
    turn = ask(page, "¿Hay alarmas de MAC flapping ahora?")
    ok(
        turn.locator(".chat-summary")
        .inner_text()
        .startswith("1 alerta abierta registrada de tipo MAC"),
        "chat: the open alarm of that type",
    )
    turn = ask(page, "¿Llegaron traps de MAC flapping en la última hora?")
    ok("alarmas abiertas: 1" in turn.inner_text(), "chat: receptions and alarms, both")
    first = page.locator(".chat-turn").first
    first.locator(".chat-detail summary").click()
    row = page.locator("tr[data-failure]", has_text="MAC flapping recurrente")
    row.locator("details summary").click()
    ok("Traps originales" in row.inner_text(), "home: the alarm keeps its original traps")
    page.locator("#resumen-asistente").screenshot(
        path=f"{SHOTS}/panel-consulta-filtrada.png", caret="initial"
    )
    go(page, lambda: row.locator("a[href^='/m/alerting/alert/']").first.click())
    ok(page.locator("#trap-count").inner_text() == "4", "counter 4")
    proof = page.locator("#trap-evidence a")
    ok(proof.count() == 4, f"four original traps linked: {proof.count()}")
    page.screenshot(path=f"{SHOTS}/alarma-con-evidencia.png", full_page=True, caret="initial")
    go(page, lambda: proof.first.click())
    ok(f"{OID}.0.1" in page.locator("#trap-detail").inner_text(), "the link opens that trap")
    page.goto(f"{BASE}/m/alerting/loops")
    ok(page.locator("h1").count() == 1 and "loop" in page.content().lower(), "M17 page works")


def recovered(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/")
    row = page.locator("tr[data-failure]", has_text="VLAN 100")
    ok(row.count() == 1 and "Resuelta" in row.inner_text(), "recovery trap closed that incident")
    other = page.locator("tr[data-failure]", has_text="VLAN 200")
    ok(other.count() == 0 or "Abierta" in other.inner_text(), "the other incident is untouched")


def phone(browser) -> None:  # type: ignore[no-untyped-def]
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    sign_in(page)
    for path in (
        "/",
        "/m/alerting/traps",
        "/m/alerting/trap-rules",
        "/m/alerting/trap-rules/new",
        "/m/alerting/",
    ):
        page.goto(BASE + path)
        page.wait_for_timeout(400)
        ok(no_overflow(page), f"phone: no horizontal overflow on {path}")
    page.goto(f"{BASE}/m/alerting/traps")
    go(page, lambda: page.locator("a[data-open-trap]").first.tap())
    ok(no_overflow(page), "phone: trap detail")
    page.goto(f"{BASE}/")
    link = page.locator("tr[data-failure] a[href^='/m/alerting/alert/']").first
    go(page, lambda: link.tap())
    ok(no_overflow(page), "phone: alarm page")
    page.screenshot(path=f"{SHOTS}/alarma-movil.png", full_page=True, caret="initial")
    ok(not errors, f"phone: no JavaScript errors {errors[:2]}")
    context.close()


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desk = chromium.new_page(viewport={"width": 1440, "height": 900})
    problems: list[str] = []
    desk.on("pageerror", lambda e: problems.append(str(e)))
    desk.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    sign_in(desk)
    {"create": create, "below": below, "alarm": alarm, "recovered": recovered}[PHASE](desk)
    ok(not problems, f"desktop: no JavaScript errors {problems[:3]}")
    if PHASE == "alarm":
        phone(chromium)
    chromium.close()
print(f"{len(FAILED)} failures")
sys.exit(1 if FAILED else 0)
