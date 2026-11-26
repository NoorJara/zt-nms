"""Chromium, desktop and phone: the sidebar that stays open, the home page with failures and the
question to the AI, and a conversation that survives refreshes without asking again.

    python3 web_round_flow.py <url> <user> <password> <shots dir>

Needs a scenario with at least one pending and one acknowledged alert, a site filter option and the
``ai`` module. Writes nothing but the session and the audit entries of the questions.
"""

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
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    asked: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/api/v1/ai/chat") else None)
    sign_in(page)
    ok(page.url.rstrip("/") == BASE, f"login opens the network state: {page.url}")
    ok(page.locator("h1:text-is('Estado de la red')").count() == 1, "title «Estado de la red»")
    ok(wait(page, lambda: page.locator("#chat-form").count() == 1), "the chat loads")
    ok(wait(page, lambda: page.locator(".home-summary").count() == 1), "the summary loads")
    rows = page.locator("tr[data-failure]")
    ok(rows.count() >= 3, f"failures listed: {rows.count()}")
    states = [rows.nth(i).get_attribute("data-state") for i in range(rows.count())]
    ok(
        states == sorted(states, key=["active", "acknowledged", "resolved"].index),
        f"pending first: {states}",
    )
    ok(page.locator("#chat-scope").inner_text() == "Toda la red", "scope: whole network")

    # ask about one failure
    page.locator("[data-ask-failure]").first.click()
    ok(page.locator("#chat-scope").inner_text().startswith("Falla #"), "scope: selected failure")
    page.fill("#chat-question", "¿Qué pasó y a quién afecta?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 60), "an answer arrives")
    ok(
        "Falla seleccionada #" in page.locator(".chat-summary").first.inner_text(),
        "the answer is about the selected failure",
    )
    ok(
        page.locator(".chat-turn a.chat-ref[href^='/m/alerting/alert/']").count() >= 1,
        "the answer links to the evidence",
    )
    ok(len(asked) == 1, f"one question, one request: {len(asked)}")
    page.fill("#chat-question", "¿Qué otras fallas hay en ese sitio?")
    box = page.locator(".home-chat").bounding_box()
    failures = page.locator("#home-failures").bounding_box()
    ok(
        box is not None
        and failures is not None
        and box["y"] >= failures["y"] + failures["height"] - 1,
        "the chat is immediately below the failures",
    )
    visible = box is not None and box["y"] < 900 and failures is not None and failures["y"] >= 0
    ok(visible, f"failures and chat are visible together (chat starts at {box and box['y']:.0f}px)")
    page.evaluate("() => window.scrollTo(0, 0)")
    send = page.locator("#chat-send").bounding_box()
    ok(
        send is not None and send["y"] + send["height"] <= 900,
        f"the whole chat box, send button included, fits the first screen ({send})",
    )
    ok(
        page.locator("[data-ask-failure]").first.evaluate("e => getComputedStyle(e).color")
        != "rgb(223, 232, 245)",
        "«Preguntar» is legible",
    )
    shot(page, path=f"{SHOTS}/inicio-escritorio.png")
    shot(page, path=f"{SHOTS}/inicio-escritorio-completo.png", full_page=True)

    # the 30 s refresh, a filter and a reload keep it, with no new request
    page.locator("body").click(position={"x": 700, "y": 20})
    with page.expect_response(lambda r: "/ui/home/failures" in r.url, timeout=45000):
        pass
    page.wait_for_timeout(500)
    ok(page.locator(".chat-turn").count() == 1, "30 s refresh keeps the conversation")
    ok(
        page.input_value("#chat-question") == "¿Qué otras fallas hay en ese sitio?",
        "30 s refresh keeps the draft",
    )
    page.reload()
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1), "reload keeps the conversation")
    ok(
        page.input_value("#chat-question") == "¿Qué otras fallas hay en ese sitio?",
        "reload keeps the draft",
    )
    page.select_option("select[name='ver']", "reconocidas")
    page.select_option("select[name='sitio']", label="Sitio ficticio Centro")
    page.click(".home-filters button")
    page.wait_for_load_state()
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1), "filter keeps the conversation")
    ok(page.locator("tr[data-failure]").count() == 1, "filter: one acknowledged in that site")
    ok("operador.ficticio" in page.locator("tr[data-failure]").first.inner_text(), "owner shown")
    ok(len(asked) == 1, f"refresh, reload and filter never ask again: {len(asked)}")
    page.click("#chat-scope-clear")
    ok(
        page.locator("#chat-scope").inner_text() == "Sitio Sitio ficticio Centro"
        or page.locator("#chat-scope").inner_text() == "Sitio ficticio Centro",
        f"scope: filtered site ({page.locator('#chat-scope').inner_text()})",
    )

    # asks only for what is missing
    page.fill("#chat-question", "¿Cómo está este equipo?")
    page.click("#chat-send")
    ok(wait(page, lambda: page.locator("#chat-need-node_id").count() == 1), "asks which device")
    ok(page.locator(".chat-turn").count() == 1, "no answer before the data")
    page.select_option("#chat-need-node_id", index=1)
    page.click("#chat-needs button")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 2, 60), "answers with the device")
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
            "Resumen de IA",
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
    ok(no_overflow(page), "phone: home has no horizontal overflow")
    page.locator("[data-ask-failure]").first.tap()
    page.fill("#chat-question", "¿Qué pasó?")
    page.tap("#chat-send")
    ok(wait(page, lambda: page.locator(".chat-turn").count() == 1, 60), "phone: an answer arrives")
    ok(no_overflow(page), "phone: the answer has no horizontal overflow")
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
