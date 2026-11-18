# ruff: noqa: E501
"""Real-browser check (Chromium via Playwright) of Inventario → POPs: header checkbox with the partial
state, count and bulk button, the empty filter, page scope (page 1 of 3), the confirmation with its
cancel, the re-checked result, «all the empty ones of this filter», and the node bulk deletion that
offers the POPs it leaves empty. Run by scripts/test_browser.sh against the development stack.
usage: pop_select.py <base_url> <user> <password> <site_id_of_TXB01>"""

import sys

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, SITE = sys.argv[1:5]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def state(page: Page) -> tuple[int, int, bool, bool]:
    return page.evaluate(
        """() => {
          const rows = [...document.querySelectorAll('.pop-pick')];
          const all = document.getElementById('pop-pick-all');
          return [rows.length, rows.filter(c => c.checked).length, all.checked, all.indeterminate];
        }"""
    )


def count_text(page: Page) -> str:
    return page.inner_text("#pop-pick-count").strip()


def btn_disabled(page: Page) -> bool:
    return page.is_disabled("#pop-del-btn")


def total(page: Page) -> int:
    return int(page.inner_text("form.row span.muted.small").split()[0])


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()

    # --- selection on page 1 of 3 ---------------------------------------------------------------
    page.goto(f"{BASE}/inventory/pops?q=TXQ")
    ok(total(page) == 130, "the filter «TXQ» lists 130 POPs")
    ok("Página 1 de 3" in page.content(), "the list shows page 1 of 3")
    rows, ticked, head, partial = state(page)
    ok((rows, ticked, head, partial) == (50, 0, False, False), "initial: 50 rows, nothing ticked")
    ok(
        count_text(page) == "0 seleccionados" and btn_disabled(page),
        "count «0 seleccionados», the bulk button is disabled",
    )
    page.click("#pop-pick-all")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (50, True, False),
        "header ticked → the 50 visible POPs, not partial",
    )
    ok(
        count_text(page) == "50 seleccionados" and not btn_disabled(page),
        "count «50 seleccionados», the button is enabled",
    )
    page.click("#pop-pick-all")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (0, False, False) and btn_disabled(page),
        "header cleared → nothing selected, button disabled",
    )
    page.click(".pop-pick >> nth=2")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (1, False, True) and count_text(page) == "1 seleccionado",
        "one row → partial state, «1 seleccionado»",
    )
    page.click("#pop-pick-all")
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (50, True, False), "header from partial → all 50 of the page")
    page.click("#pop-pick-all")
    sent_p1 = page.evaluate(
        "() => new FormData(document.getElementById('popdel')).getAll('site_ids')"
    )
    ok(sent_p1 == [], "nothing is sent after clearing")

    page.goto(f"{BASE}/inventory/pops?q=TXQ&page=3")
    rows, ticked, head, partial = state(page)
    ok((rows, ticked) == (30, 0), "page 3 holds its own 30 rows, nothing carried over")
    page.click("#pop-pick-all")
    ids3 = page.evaluate("() => new FormData(document.getElementById('popdel')).getAll('site_ids')")
    ok(len(ids3) == 30, "page 3's box selects only its 30 POPs")

    page.goto(f"{BASE}/inventory/pops?q=TXQ&empty=1")
    rows, *_ = state(page)
    ok(
        rows == 50 and total(page) == 129,
        "«solo sitios vacíos» + filter: 129 empty POPs (TXQ999 has nodes), page of 50",
    )

    # --- three selected, preview, cancel keeps them -----------------------------------------------
    page.goto(f"{BASE}/inventory/pops?q=TXQ00")
    page.click(".pop-pick >> nth=0")
    page.click(".pop-pick >> nth=1")
    page.click(".pop-pick >> nth=2")
    ok(count_text(page) == "3 seleccionados", "«3 seleccionados»")
    page.click("#pop-del-btn")
    page.wait_for_load_state()
    body = page.content()
    ok(
        ("Borrar 3 sitio(s)" in body and "se borrarán</strong>" not in body)
        or "Se borrarán <strong>3</strong>" in body,
        "the confirmation shows the 3 affected POPs",
    )
    ok("requieren revisión" in body, "the confirmation says how many need a review")
    page.click("text=Cancelar")
    page.wait_for_load_state()
    page.goto(f"{BASE}/inventory/pops?q=TXQ")
    ok(total(page) == 130, "after «Cancelar» every record is still there (130)")

    # --- a POP with nodes among them: re-checked result -------------------------------------------
    page.goto(f"{BASE}/inventory/pops?q=TXQ99")
    rows, *_ = state(page)
    ok(rows == 10, "«TXQ99» lists 10 POPs (nine empty and TXQ999 with 2 nodes)")
    page.click("#pop-pick-all")
    page.click("#pop-del-btn")
    page.wait_for_load_state()
    body = page.content()
    ok("Se borrarán <strong>9</strong>" in body, "preview: 9 will be deleted")
    ok(
        "tiene 2 nodo(s)" in body and "198.18.246.1" in body,
        "preview: TXQ999 needs a review, with its nodes shown",
    )
    page.click('button:has-text("Borrar 9 sitio(s)")')
    page.wait_for_load_state()
    body = page.content()
    ok(
        "Sitios borrados (9)" in body and "Requieren revisión (1)" in body,
        "result: 9 deleted, 1 needs a review",
    )
    ok(
        "tiene 2 nodo(s)" in body and "revisar y borrar" in body,
        "result: the reason and a link to the individual deletion",
    )
    page.goto(f"{BASE}/inventory/pops?q=TXQ99")
    rows, *_ = state(page)
    ok(rows == 1, "TXQ999 (with nodes) is still there")

    # --- all the empty ones of the filter in one operation ----------------------------------------
    page.goto(f"{BASE}/inventory/pops?q=TXQ")
    btn = page.locator('button[name="scope"][value="all_empty"]')
    ok(
        "120 sitios vacíos" in btn.inner_text(),
        f"the filter button offers «{btn.inner_text().strip()}»",
    )
    btn.click()
    page.wait_for_load_state()
    body = page.content()
    ok("Borrar 120 sitio(s)" in body, "preview of all the empty ones: 120, from all pages")
    page.click('button:has-text("Borrar 120 sitio(s)")')
    page.wait_for_load_state()
    body = page.content()
    ok("Sitios borrados (120)" in body, "result: the 120 empty POPs deleted in one operation")
    page.goto(f"{BASE}/inventory/pops?q=TXQ")
    ok(total(page) == 1, "only TXQ999 (with nodes) remains of the filter")

    # --- bulk node deletion offers the POP it leaves empty -----------------------------------------
    page.goto(f"{BASE}/inventory/nodes?site={SITE}&per_page=50")
    page.click("#node-pick-all")
    page.click('button:has-text("Borrar los seleccionados")')
    page.wait_for_load_state()
    body = page.content()
    ok("Borrar 40 nodos" in body, "40 nodes selected for deletion")
    ok(
        "Sitios que quedarían sin nodos (1)" in body and "TXB01" in body,
        "the confirmation lists TXB01 as left empty",
    )
    ok(
        page.locator('input[name="also_pops"]').is_visible(),
        "«Eliminar también los POPs que queden vacíos» is offered",
    )
    page.fill('input[name="confirm"]', "40")
    page.check('input[name="also_pops"]')
    page.click('button:has-text("Borrar")')
    page.wait_for_load_state()
    body = page.content()
    ok("40</strong> nodo(s) borrados" in body, "result: the 40 nodes deleted")
    ok(
        "Sitios borrados (1)" in body and "TXB01" in body,
        "result: the POP that was left empty deleted too",
    )
    page.goto(f"{BASE}/inventory/pops?q=TXB01")
    ok(total(page) == 0, "TXB01 is gone from the POP list")

    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
