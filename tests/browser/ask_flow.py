"""Chromium walk of «Preguntar a la IA» on the home page: the same click shows what happened to
that alarm, before anything is typed. Over the SYNTHETIC trap and optical fixtures.

    python3 ask_flow.py <url> <user> <password> <shots dir> <alarm>:<expected,…> [more alarms]

The first two alarms are meant to be on one device; the walk visits them in the order given.
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE, USER, PASSWORD, SHOTS = sys.argv[1:5]
ALARMS = [(a.split(":", 1)[0], a.split(":", 1)[1].split("|")) for a in sys.argv[5:]]
CHECK = "¿qué reviso primero?"
FAILED: list[str] = []
SAID: dict[str, dict[str, object]] = {}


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


def sign_in(page) -> None:  # type: ignore[no-untyped-def]
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    with page.expect_navigation():
        page.click('button[type="submit"]')


def pick(page, alarm: str, *, touch: bool = False) -> None:  # type: ignore[no-untyped-def]
    link = page.locator(f'a[data-ask="{alarm}"]')
    with page.expect_navigation():
        link.tap() if touch else link.click()
    page.wait_for_selector(f'#chat-brief[data-alert="{alarm}"]')
    page.wait_for_timeout(900)  # htmx settles and the chat scrolls into place


def in_view(page, selector: str) -> bool:  # type: ignore[no-untyped-def]
    box = page.locator(selector).bounding_box()
    return (
        box is not None
        and box["y"] >= -1
        and box["y"] + box["height"] <= (page.viewport_size["height"] + 1)
    )


def one_brief(page, alarm: str) -> bool:  # type: ignore[no-untyped-def]
    return (
        page.locator("#chat-brief").count() == 1
        and page.locator("#chat-brief").get_attribute("data-alert") == alarm
        and page.locator("#chat-form").count() == 1
    )


def after_click(page, alarm: str, expected: list[str], asked: list[str], tag: str) -> None:  # type: ignore[no-untyped-def]
    before = len(asked)
    page.screenshot(path=f"{SHOTS}/{tag}-{alarm}.png", caret="initial")
    brief = page.locator("#chat-brief")
    said = brief.inner_text()
    ok(one_brief(page, alarm), f"#{alarm}: one answer, for this alarm")
    ok(f"#{alarm} " in page.locator("#chat-context").inner_text(), f"#{alarm}: the context")
    ok(page.locator("tr.picked a[data-ask]").get_attribute("data-ask") == alarm, "its row marked")
    ok(page.locator(".chat-turn").count() == 0, f"#{alarm}: nothing from another alarm")
    ok(page.input_value("#chat-question") == "", f"#{alarm}: nothing typed")
    missing = [x for x in expected if x not in said]
    ok(not missing, f"#{alarm}: names its own data; missing: {missing}")
    ok(page.locator(".chat-proof").get_attribute("open") is None, "evidence folded")
    card = page.locator("#chat-brief").bounding_box()
    field = page.locator("#chat-question").bounding_box()
    gap = field["y"] - (card["y"] + card["height"])
    ok(0 <= gap <= 60, f"the follow-up is right below the card ({gap:.0f} px)")
    ok(in_view(page, "#chat-question"), f"#{alarm}: the follow-up is in sight")
    ok(len(asked) == before, f"#{alarm}: the model was not asked")


def desk(browser) -> None:  # type: ignore[no-untyped-def]
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    asked: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on(
        "request",
        lambda r: asked.append(r.url) if r.method == "POST" and "/ai/chat" in r.url else None,
    )
    sign_in(page)
    page.goto(f"{BASE}/")
    for alarm, expected in ALARMS:
        pick(page, alarm)
        after_click(page, alarm, expected, asked, "clic")
        ok(in_view(page, "#chat-brief"), f"#{alarm}: the whole answer is in sight")
        SAID[alarm] = {"que_paso": page.locator("#chat-brief").inner_text()}
        page.locator(".chat-proof > summary").click()
        SAID[alarm]["evidencia"] = page.locator(".chat-proof li").all_inner_texts()
        hrefs = page.locator(".chat-proof a").evaluate_all(
            "a => a.map(x => x.getAttribute('href'))"
        )
        bad = [h for h in hrefs if page.request.get(BASE + h).status != 200]
        ok(bool(hrefs) and not bad, f"#{alarm}: {len(hrefs)} evidence links open; broken: {bad}")
        page.locator(".chat-proof > summary").click()
    ok(not asked, "three alarms picked and nothing sent to the chat")

    for alarm, _ in ALARMS:
        pick(page, alarm)
        ok(page.locator(".chat-turn").count() == 0, f"#{alarm}: no turns yet")
        page.fill("#chat-question", CHECK)
        page.click("#chat-send")
        answered = wait(page, lambda: page.locator(".chat-turn").count() == 1)
        ok(answered, f"#{alarm}: «{CHECK}» answered")
        turn = page.locator(".chat-turn").first
        SAID[alarm]["que_reviso"] = turn.inner_text()
        checks = turn.locator(".chat-first, .chat-checks li")
        cites = turn.locator(".chat-first a.chat-cite, .chat-checks a.chat-cite")
        ok(checks.count() >= 1 and cites.count() == checks.count(), "every check has its citation")
        SAID[alarm]["comprobaciones"] = checks.evaluate_all("a => a.map(x => x.dataset.check)")
        SAID[alarm]["citas"] = cites.all_text_contents()
        quoted = checks.first.get_attribute("data-check") or ""
        cited = page.request.get(BASE + cites.first.get_attribute("href"))
        body = browser.new_page()
        body.set_content(cited.text())
        ok(
            cited.status == 200
            and " ".join(quoted.split()) in " ".join(body.inner_text("body").split()),
            f"#{alarm}: the cited page holds the sentence: {cites.first.inner_text()}",
        )
        body.close()
        ok(one_brief(page, alarm), "the first answer stays, once")
        page.locator("#home-chat").screenshot(path=f"{SHOTS}/revisar-{alarm}.png", caret="initial")

    # the 30 s refresh, a reload and the same row again: nothing repeated, nothing asked
    last = ALARMS[-1][0]
    count = len(asked)
    page.fill("#chat-question", "borrador")
    with page.expect_response(lambda r: "/ui/home/failures" in r.url, timeout=45000):
        pass
    page.wait_for_timeout(900)
    ok(one_brief(page, last) and page.locator(".chat-turn").count() == 1, "30 s refresh: once")
    ok(page.input_value("#chat-question") == "borrador", "30 s refresh keeps the draft")
    page.reload()
    page.wait_for_selector("#chat-brief")
    page.wait_for_timeout(900)
    ok(one_brief(page, last) and page.locator(".chat-turn").count() == 1, "reload: once")
    pick(page, last)
    ok(one_brief(page, last) and page.locator(".chat-turn").count() == 1, "same row again: once")
    for alarm, _ in ALARMS:
        pick(page, alarm)
        turn = page.locator(".chat-turn")
        ok(
            turn.count() == 1 and turn.inner_text() == SAID[alarm]["que_reviso"],
            f"#{alarm}: back to its row, only its own answer",
        )
    ok(len(asked) == count == len(ALARMS), f"one question per alarm asked: {len(asked)}")
    ok(not errors, f"no console errors: {errors}")
    page.close()


def phone(browser) -> None:  # type: ignore[no-untyped-def]
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    sign_in(page)
    page.goto(f"{BASE}/")
    alarm = ALARMS[0][0]
    pick(page, alarm, touch=True)
    page.screenshot(path=f"{SHOTS}/movil-{alarm}.png", caret="initial")
    top = page.locator("#chat-brief").bounding_box()
    ok(top is not None and 0 <= top["y"] < 400, f"phone: the answer starts in sight ({top})")
    ok(
        bool(page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")),
        "phone: no horizontal overflow",
    )
    context.close()


with sync_playwright() as pw:
    chromium = pw.chromium.launch()
    desk(chromium)
    phone(chromium)
    chromium.close()
Path(f"{SHOTS}/respuestas.json").write_text(json.dumps(SAID, ensure_ascii=False, indent=1))
print(f"{len(FAILED)} failure(s)")
sys.exit(1 if FAILED else 0)
