"""Chromium, desktop and phone: the sidebar that stays open, the home page with failures and the
question to the AI, and a conversation that survives refreshes without asking again.

    python3 web_round_flow.py <url> <user> <password> <shots dir>

Needs a scenario with at least one pending and one acknowledged alert, a site filter option and the
``ai`` module. Writes nothing but the session and the audit entries of the questions.
"""

import re
import sys
import time

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS = sys.argv[1:5]
FAILED: list[str] = []


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def wait(page, condition, seconds: float = 20) -> bool:  # type: ignore[no-untyped-def]
    # the CSP forbids string predicates: poll from here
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


def group(page, label):  # type: ignore[no-untyped-def]
    return page.locator("details.nav-group").filter(
        has=page.locator(f"summary span.nav-label:text-is('{label}')")
    )


def is_open(locator) -> bool:  # type: ignore[no-untyped-def]
    return locator.get_attribute("open") is not None


def shot(page, **kw) -> None:  # type: ignore[no-untyped-def]
    # «caret=initial»: the default injects an inline style, which the CSP rightly refuses
    page.screenshot(caret="initial", **kw)


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()


def desktop(browser) -> None:  # type: ignore[no-untyped-def]
    page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
    errors: list[str] = []
    asked: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/api/v1/ai/chat") else None)
    sign_in(page)
    ok(page.url.rstrip("/") == BASE, f"login opens the network state: {page.url}")
    ok(page.locator("h1:text-is('Estado de la red')").count() == 1, "title «Estado de la red»")
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1), "the chat loads")
    panel = page.locator("#resumen-asistente")
    ok(
        panel.count() == 1 and page.locator("main section.home-assistant").count() == 1,
        "one single panel «Resumen de red y asistente»",
    )
    tops = [
        page.locator(sel).first.bounding_box()["y"]
        for sel in ("#home-panels", "#resumen-asistente", "#home-head", ".home-rows", "#home-chat")
    ]
    ok(tops == sorted(tops), f"indicators first, then header, table and chat: {tops}")
    last = page.evaluate("() => document.querySelector('main').lastElementChild.id")
    ok(last == "resumen-asistente", f"the panel is the last block of the page: {last}")
    head = page.locator("#home-head").inner_text()
    ok(
        all(
            head.count(w) == 1
            for w in (
                "Alcance:",
                "nodos disponibles",
                "alertas abiertas",
                "pendientes",
                "Actualizado",
            )
        ),
        f"header says each thing once: {head}",
    )
    open_in_header = re.search(r"(\d+) alertas abiertas", head).group(1)  # type: ignore[union-attr]
    rows = page.locator("tr[data-failure]")
    ok(0 < rows.count() <= 5, f"at most five rows: {rows.count()}")
    fits = page.evaluate(
        "() => [...document.querySelectorAll('#home-failures, #home-failures *')]"
        ".every(e => e.scrollHeight <= e.clientHeight + 1 || "
        "getComputedStyle(e).overflowY === 'visible')"
    )
    ok(fits, "the table has no inner scroll")
    ok(page.locator("a[data-ask]").first.inner_text() == "Preguntar a la IA", "«Preguntar a la IA»")
    shot(page, path=f"{SHOTS}/inicio-completo.png", full_page=True)

    # the whole network: the chat, the header and the full list say the same total
    page.fill("#chat-question", "¿Qué fallas hay ahora?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 200), "an answer arrives")
    answer = page.locator(".chat-summary").first.inner_text()
    ok(answer.startswith(open_in_header + " "), f"chat and header agree: {answer}")
    href = page.locator("#home-all-alerts").get_attribute("href")
    other = page.context.new_page()
    other.goto(BASE + href)
    listed = other.locator("#alerts-filter").inner_text()
    ok(f"{open_in_header} alertas" in listed, f"«Ver todas las alertas» agrees: {listed}")
    other.close()
    page.locator(".chat-detail summary").first.click()
    evidence = page.locator(".chat-evidence li")
    texts = [evidence.nth(i).inner_text() for i in range(evidence.count())]
    ok(
        bool(texts) and all("Fuente: " in t and "Abrir E" in t and len(t) > 40 for t in texts),
        f"each reference is readable and linked ({len(texts)})",
    )

    page.fill("#chat-question", "¿Hay alarmas LLDP ahora?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 2, 200), "LLDP answered")
    lldp = page.locator(".chat-turn").last
    summary = lldp.locator(".chat-summary").inner_text()
    print("   LLDP ->", summary)
    ok("LLDP" in summary and "BGP" not in lldp.inner_text(), "LLDP only, no other categories")

    # one alarm: its context, since when and the evidence, with its record
    with page.expect_navigation():
        page.locator("a[data-ask]").first.click()
    ok(wait(page, lambda: page.locator("#chat-brief").count() == 1), "choosing tells what happened")
    ok(page.locator(".chat-turn").count() == 0, "the network answers stay out of the alarm")
    context = page.locator("#chat-scope").inner_text()
    ok(re.match(r"Alerta #\d+ · .+ · .+", context) is not None, f"context: {context}")
    number = re.search(r"#(\d+)", context).group(1)  # type: ignore[union-attr]
    ok(page.locator("tr.picked").count() == 1, "the chosen row is marked, the table stays")
    page.fill("#chat-question", "¿desde cuándo y qué evidencia hay?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 200), "about the alarm")
    turn = page.locator(".chat-turn").last
    said = turn.inner_text()
    print("   alarm ->", turn.locator(".chat-summary").inner_text())
    ok(f"Alerta #{number}" in said and "abierta desde el" in said, "since when")
    record = turn.locator("a.chat-all")
    ok(record.get_attribute("href") == f"/m/alerting/alert/{number}", "links its record")
    shot(panel, path=f"{SHOTS}/panel-respuesta.png")

    # the 30 s refresh and a reload keep view, selection, draft and conversation, asking nothing
    page.fill("#chat-question", "borrador sin enviar")
    page.locator("body").click(position={"x": 700, "y": 20})
    with page.expect_response(lambda r: "/ui/home/failures" in r.url, timeout=45000):
        pass
    page.wait_for_timeout(800)
    ok(page.locator(".chat-turn").count() == 1, "30 s refresh keeps the conversation")
    ok(page.input_value("#chat-question") == "borrador sin enviar", "keeps the draft")
    ok(page.locator("tr.picked").count() == 1, "keeps the selection")
    page.reload()
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1), "reload keeps the talk")
    ok(page.input_value("#chat-question") == "borrador sin enviar", "reload keeps the draft")
    ok(f"#{number}" in page.locator("#chat-scope").inner_text(), "reload keeps the selection")
    with page.expect_navigation():
        page.click("#chat-unpick")
    ok(
        wait(
            page,
            lambda: (
                page.locator("#chat-scope").count() == 1
                and page.locator("#chat-scope").inner_text() == "Toda la red"
            ),
        ),
        "the selection can be removed",
    )
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 3), "the whole talk is back")
    with page.expect_navigation():
        page.get_by_role("link", name="Actividad reciente").click()
    kinds = page.locator("tr[data-activity] .hr-type").all_inner_texts()
    ok(0 < len(kinds) <= 5, f"activity names its types: {kinds}")
    page.select_option("select[name='sitio']", index=1)
    chosen = page.locator("select[name='sitio'] option:checked").inner_text()
    with page.expect_navigation():
        page.click(".home-filters button")
    ok(f"sitio {chosen}" in page.locator("#home-head").inner_text(), "header: the site")
    ok(page.locator(".home-tabs a.active").inner_text() == "Actividad reciente", "keeps the tab")
    ok(
        wait(
            page,
            lambda: (
                page.locator("#chat-scope").count() == 1
                and page.locator("#chat-scope").inner_text() == f"Sitio {chosen}"
            ),
        ),
        "chat: the site",
    )
    with page.expect_navigation():
        page.click("#chat-whole")
    ok(
        wait(
            page,
            lambda: (
                page.locator("#chat-scope").count() == 1
                and page.locator("#chat-scope").inner_text() == "Toda la red"
            ),
        ),
        "«Toda la red»",
    )
    ok(len(asked) == 3, f"nothing but the three questions asked the assistant: {len(asked)}")
    page.click("#chat-reset")

    # asks only for what is missing
    page.fill("#chat-question", "¿Cómo está este equipo?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator("#chat-need-node_id").count() == 1), "asks which device")
    ok(page.locator(".chat-turn").count() == 0, "no answer before the data")
    page.select_option("#chat-need-node_id", index=1)
    page.click("#chat-needs button")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 200), "answers with the device")
    ok(no_overflow(page), "desktop: no horizontal overflow")

    # sidebar: Sistema stays open after choosing, one click to the next, reload, keyboard
    system = group(page, "Sistema")
    system.locator("summary").click()
    ok(is_open(system), "a click opens Sistema")
    with page.expect_navigation():
        page.get_by_role("link", name="Usuarios", exact=True).click()
    system = group(page, "Sistema")
    active = system.locator("a.active")
    ok(is_open(system) and active.inner_text() == "Usuarios", "Sistema stays open, option marked")
    ok(system.locator(".nav-menu a:visible").count() >= 4, "the other options stay visible")
    shot(page, path=f"{SHOTS}/sistema-abierto-escritorio.png")
    page.locator("main").click(position={"x": 400, "y": 300})
    ok(system.locator(".nav-menu a:visible").count() >= 4, "touching the page does not close it")
    with page.expect_navigation():
        page.get_by_role("link", name="Auditoría", exact=True).click()  # one click
    system = group(page, "Sistema")
    ok("/admin/audit" in page.url and is_open(system), "one click to another option")
    page.reload()
    system = group(page, "Sistema")
    ok(
        is_open(system) and system.locator("a.active").inner_text() == "Auditoría",
        "reload keeps the active section",
    )
    ai = group(page, "IA / ML")
    ai.locator("summary").focus()
    page.keyboard.press("Enter")
    ok(is_open(ai), "keyboard: Enter opens IA / ML")
    labels = [t.strip() for t in ai.locator(".nav-menu a").all_inner_texts()]
    ok(
        labels
        == [
            "Asistente operacional",
            "Anomalías",
            "Entrega de turno",
            "Documentos (RAG)",
            "Motor del asistente",
        ],
        f"IA / ML options: {labels}",
    )
    page.keyboard.press("Tab")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    ok(
        "/m/ai/assistant" in page.url and is_open(group(page, "IA / ML")),
        "keyboard: chooses an option and the group stays open",
    )
    page.click("#app-nav-toggle")
    page.reload()
    ok(
        "sidebar-collapsed" in (page.get_attribute("#app-sidebar", "class") or ""),
        "a collapsed sidebar stays collapsed after reload",
    )
    group(page, "Sistema").locator("summary").click()
    ok(
        is_open(group(page, "Sistema"))
        and "sidebar-collapsed" not in (page.get_attribute("#app-sidebar", "class") or ""),
        "from the rail one click expands and opens the group",
    )
    ok(not errors, f"desktop: no JavaScript errors {errors[:3]}")
    page.close()


def phone(browser) -> None:  # type: ignore[no-untyped-def]
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    sign_in(page)
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1), "phone: the chat loads")
    page.wait_for_timeout(500)  # htmx settles and the chat binds its form
    ok(no_overflow(page), "phone: home has no horizontal overflow")
    page.fill("#chat-question", "¿Qué fallas hay ahora?")
    page.tap("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 200), "phone: an answer arrives")
    page.locator(".chat-detail summary").first.tap()
    ok(no_overflow(page), "phone: the answer and its references have no horizontal overflow")
    page.tap("#chat-reset")
    with page.expect_navigation():
        page.locator("a[data-ask]").first.tap()
    ok(
        wait(
            page,
            lambda: (
                page.locator("#chat-scope").count() == 1
                and page.locator("#chat-scope").inner_text().startswith("Alerta #")
            ),
        ),
        "phone: the alarm as context",
    )
    row = page.locator("tr[data-failure]").first
    what, where, ago = (row.locator(c).bounding_box() for c in (".hr-what", ".hr-where", ".hr-age"))
    care = row.locator(".hr-care").bounding_box()
    ok(
        what["y"] < where["y"] <= care["y"] and abs(ago["y"] - where["y"]) < 6,
        "phone: what happened, then where and how long ago, attention after",
    )
    page.locator("#resumen-asistente").evaluate("e => e.scrollIntoView()")
    shot(page, path=f"{SHOTS}/panel-movil.png")
    shot(page, path=f"{SHOTS}/inicio-movil.png", full_page=True)
    page.tap("#app-nav-toggle")
    system = group(page, "Sistema")
    system.locator("summary").tap()
    ok(is_open(system), "phone: a tap opens Sistema")
    with page.expect_navigation():
        page.get_by_role("link", name="Usuarios", exact=True).tap()
    ok(
        "sidebar-collapsed" in (page.get_attribute("#app-sidebar", "class") or ""),
        "phone: the drawer is closed on the new page (the page is visible)",
    )
    page.tap("#app-nav-toggle")
    system = group(page, "Sistema")
    ok(
        is_open(system) and system.locator("a.active").inner_text() == "Usuarios",
        "phone: opening the menu shows Sistema unfolded with the option marked",
    )
    shot(page, path=f"{SHOTS}/sistema-abierto-movil.png")
    with page.expect_navigation():
        page.get_by_role("link", name="Auditoría", exact=True).tap()
    ok("/admin/audit" in page.url, "phone: one tap to another option")
    ok(no_overflow(page), "phone: no horizontal overflow")
    ok(not errors, f"phone: no JavaScript errors {errors[:3]}")
    context.close()


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desktop(chromium)
    phone(chromium)
    chromium.close()
print(f"{len(FAILED)} failures")
sys.exit(1 if FAILED else 0)
