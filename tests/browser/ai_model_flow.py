"""Real-browser check of the assistant's model selector against an instance whose model is
configured (Chromium via Playwright): the selector offers the model, the button says it is working,
the answer names the model engine, cites evidence and never says «Confirmado», and nothing
overflows at phone width.
usage: ai_model_flow.py <base_url> <user> <password> <shots_dir> <escritorio|movil> [node text]
With a node text (e.g. PE-RAN-LAB1) the node is the first option containing it."""

import re
import sys

from playwright.sync_api import expect, sync_playwright

BASE, USER, PASSWORD, SHOTS, VIEW = sys.argv[1:6]
NODE = sys.argv[6] if len(sys.argv) > 6 else "agg-demo-01 · 198.18.242.1"
SIZE = {"escritorio": (1440, 900), "movil": (390, 844)}[VIEW]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + f"[{VIEW}] {what}")
    print(CHECKS[-1])
    if not cond:
        sys.exit(1)


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded

    def pick_node() -> None:
        labels = page.locator('select[name="node_id"] option').all_inner_texts()
        page.select_option('select[name="node_id"]', label=next(t for t in labels if NODE in t))

    agent = page.locator('select[name="mode"] option[value="agent"]')
    ok(page.locator('select[name="mode"]').count() == 1, "the engine selector is on the form")
    ok(agent.is_enabled(), "the model option is enabled (the model is configured)")
    ok(
        "puede tardar" in page.inner_text("#ai-mode-hint"),
        "the form says a model answer can take time",
    )
    ok(page.locator("#ai-mode").input_value() == "rules", "the rules are the default engine")
    pick_node()
    page.fill('input[name="question"]', "¿Cómo está este nodo y qué alertas tiene?")
    page.select_option("#ai-mode", "agent")
    page.screenshot(path=f"{SHOTS}/modelo-{VIEW}-formulario.png", full_page=True)
    # The busy state, observed without leaving the page: a page cannot be queried while the long
    # POST is in flight, so this first submit is cancelled by an earlier listener of the document.
    page.evaluate("document.addEventListener('submit', e => e.preventDefault(), true)")
    page.click("#ai-submit")
    expect(page.locator("#ai-submit")).to_be_disabled(timeout=5000)
    ok(
        "Consultando al modelo" in page.inner_text("#ai-submit"),
        "the button says the model is working and cannot be pressed twice",
    )
    ok(page.locator("form.ai-form").get_attribute("aria-busy") == "true", "the form is marked busy")
    # The real submit, on a fresh page: the answer arrives after the model has worked
    page.goto(f"{BASE}/m/ai/assistant")
    page.click("#ai-advanced > summary")  # the detailed form is folded
    pick_node()
    page.fill('input[name="question"]', "¿Cómo está este nodo y qué alertas tiene?")
    page.select_option("#ai-mode", "agent")
    page.click("#ai-submit", no_wait_after=True)  # the answer takes a while: do not wait for it
    page.wait_for_selector("#resumen", timeout=240000)
    page.wait_for_load_state()
    body = page.inner_text("main")
    ok("Motor: llm:" in body, "the answer names the model engine")
    ok(
        page.locator("#ai-mode").input_value() == "agent",
        "the engine choice is kept after the answer",
    )
    summary = page.inner_text("#resumen")
    ok(
        "Además" not in summary or re.search(r"[.!?…]\s+Además", summary) is not None,
        f"the summary has a full stop before «Además» ({summary[:120]!r})",
    )
    ok(page.locator(".ai-claim").count() >= 1, "the answer has at least one claim")
    ok(page.locator(".ai-claim a[href^='#ev-']").count() >= 1, "the claims cite evidence")
    ok(
        "Confirmado" not in page.locator("section[aria-label='Evidencia']").inner_text(),
        "a model claim is never «Confirmado»",
    )
    ok(
        "Fuentes y citas" in body and "Evidencia faltante" in body,
        "sources and missing evidence are shown",
    )
    over = page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    ok(over <= 0, f"no horizontal overflow ({over}px)")
    ok(not errors, f"no JavaScript errors ({errors})")
    page.screenshot(path=f"{SHOTS}/modelo-{VIEW}-respuesta.png", full_page=True)
    browser.close()
print(f"BROWSER OK: {len(CHECKS)} checks")
