"""Real-browser check (Chromium via Playwright) of the «Seleccionar todos los de esta página» box of
Inventario → Nodos. Run by scripts/test_browser.sh against the development stack; never by pytest.
usage: node_select.py <base_url> <user> <password> <site_id>"""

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
    """(row boxes, ticked rows, header checked, header indeterminate)"""
    return page.evaluate(
        """() => {
          const rows = [...document.querySelectorAll('.node-pick')];
          const all = document.getElementById('node-pick-all');
          return [rows.length, rows.filter(c => c.checked).length, all.checked, all.indeterminate];
        }"""
    )


def sent(page: Page) -> list[str]:
    """The ids the bulk-delete form would submit: the existing selection the bulk actions use."""
    return page.evaluate(
        "() => new FormData(document.getElementById('bulkdel')).getAll('node_ids')"
    )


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

    page.goto(f"{BASE}/inventory/nodes?site={SITE}&per_page=10&page=1")
    ok("página 1 de 4" in page.content(), "the list shows page 1 of 4")
    rows, ticked, head, partial = state(page)
    ok((rows, ticked, head, partial) == (10, 0, False, False), "initial: 10 rows, nothing ticked")

    page.click("#node-pick-all")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (10, True, False),
        "header ticked → the 10 visible nodes, not partial",
    )
    ids1 = sent(page)
    ok(len(ids1) == 10, "the bulk form would send exactly those 10 ids")

    page.click("#node-pick-all")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (0, False, False),
        "header cleared → the page selection is removed",
    )
    ok(sent(page) == [], "nothing is sent after clearing")

    page.click(".node-pick >> nth=3")
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (1, False, True), "one row ticked → header in the partial state")
    page.click(".node-pick >> nth=5")
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (2, False, True), "two rows ticked → still partial")

    page.click("#node-pick-all")  # from the partial state: selects the whole page
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (10, True, False), "header from partial → all 10 ticked")
    page.click(".node-pick >> nth=0")
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (9, False, True), "untick one of the 10 → partial again (9)")
    for i in range(1, 10):
        page.click(f".node-pick >> nth={i}")
    rows, ticked, head, partial = state(page)
    ok(
        (ticked, head, partial) == (0, False, False),
        "untick every row → header unticked, not partial",
    )
    for i in range(10):
        page.click(f".node-pick >> nth={i}")
    rows, ticked, head, partial = state(page)
    ok((ticked, head, partial) == (10, True, False), "tick every row by hand → header ticked")

    # the real bulk action reads that selection: 10 nodes, not 40
    page.click('button:has-text("Borrar los seleccionados")')
    page.wait_for_load_state()
    ok(
        "Borrar 10 nodos" in page.content(),
        "«Borrar los seleccionados» previews 10 nodes (page 1 of 4)",
    )

    # another page: its own rows, nothing carried over
    page.goto(f"{BASE}/inventory/nodes?site={SITE}&per_page=10&page=2")
    rows, ticked, head, partial = state(page)
    ok(
        (rows, ticked, head, partial) == (10, 0, False, False),
        "page 2: own 10 rows, nothing ticked",
    )
    page.click("#node-pick-all")
    ids2 = sent(page)
    ok(
        len(ids2) == 10 and not set(ids1) & set(ids2),
        "page 2 box selects page 2's own 10 (none of page 1)",
    )

    # a filter narrows the page: the box only covers what the filter shows
    page.goto(f"{BASE}/inventory/nodes?site={SITE}&per_page=10&q=198.18.248.4")
    rows, *_ = state(page)
    page.click("#node-pick-all")
    rows2, ticked, head, partial = state(page)
    ok(
        rows == rows2 == len(sent(page)) == ticked < 10,
        f"filtered list: the box covers its {rows} rows only",
    )

    ok(not errors, f"no JavaScript errors in the page ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
