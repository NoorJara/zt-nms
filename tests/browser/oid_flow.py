# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of «Probar un OID en los seleccionados» from «Ver brechas»
against the development stack and the lab nodes: import → discovery → «Ver brechas» → select (page,
partial, count) → probe a scalar (valid / timeout) → an absent OID → a table whose indexes differ per
node → review → confirm → idempotent retry → waiting / measuring.
usage: oid_flow.py <base_url> <user> <password> <credential_name> <xlsx> <shots_dir>"""

import re
import sys
import time

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, CRED, XLSX, SHOTS = sys.argv[1:7]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def wait_done(page: Page, selector: str, text: str, timeout: int = 150) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if text in page.inner_text(selector):
            return
        time.sleep(2)
        page.reload()
    ok(False, f"timed out waiting for «{text}»")


def probe(page: Page, gap_url: str, oid: str, name: str, **extra: str) -> None:
    page.goto(gap_url)
    page.click("#oid-pick-all")
    page.fill('input[name="oid"]', oid)
    page.fill('input[name="name"]', name)
    page.fill('input[name="unit"]', extra.get("unit", ""))
    page.fill('input[name="interval_s"]', "60")
    if extra.get("name_oid"):
        page.click("details.adv summary")
        page.fill('input[name="name_oid"]', extra["name_oid"])
    page.click("#oid-probe-btn")
    page.wait_for_load_state()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/login")
    page.fill('input[name="username"]', USER)
    page.fill('input[name="password"]', PASSWORD)
    page.click('button[type="submit"]')
    page.wait_for_load_state()

    # import the lab nodes (3 of them) and let them be discovered
    page.goto(f"{BASE}/m/discovery/bulk")
    page.set_input_files('input[name="file"]', XLSX)
    page.select_option('select[name="snmp1"]', label=f"{CRED} (v2c)")
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    page.click('button:has-text("Vista previa")')
    page.wait_for_load_state()
    page.click('button:has-text("Importar y descubrir")')
    page.wait_for_load_state()
    batch = page.url.split("/bulk/")[1].split("/")[0]
    deadline = time.time() + 300
    while time.time() < deadline:
        txt = page.inner_text("#import-progress")
        m = re.search(
            r"completo (\d+) · parcial (\d+) · falló (\d+)(?: · sin terminar (\d+))?", txt
        )
        if "Terminada" in txt and m and int(m.group(1)) + int(m.group(2)) + int(m.group(3)) >= 3:
            break
        time.sleep(5)
        page.reload()
    ok(
        "Terminada" in page.inner_text("#import-progress"),
        "the lab nodes were imported and discovered",
    )

    # Elegir qué monitorear → Ver brechas: a capability none of the nodes has (all in the gap)
    page.goto(f"{BASE}/m/discovery/bulk/{batch}/review")
    hrefs = page.locator('a:has-text("Ver brechas")').evaluate_all(
        "els => els.map(e => e.getAttribute('href'))"
    )
    gap = None
    for href in [h for h in hrefs if h and "kind=absent" in h]:
        page.goto(f"{BASE}{href}")
        text = page.inner_text("main")
        # both lab nodes that have an interface table, with different interfaces
        if "172.31.10.11" in text and "172.31.10.17" in text:
            gap = href
            break
    ok(
        gap is not None,
        "«Ver brechas» is reachable from «Elegir qué monitorear» (a gap with the two nodes that have interface tables)",
    )
    page.goto(f"{BASE}{gap}")
    body = page.inner_text("main")
    ok(
        "Probar un OID en los seleccionados" in body,
        "the gap page offers «Probar un OID en los seleccionados»",
    )
    ok(
        page.is_disabled("#oid-probe-btn")
        and "0 seleccionados" in page.inner_text("#oid-pick-count"),
        "nothing selected: the button is disabled, «0 seleccionados»",
    )
    rows = page.locator(".oid-pick").count()
    page.click(".oid-pick >> nth=0")
    ok(
        page.evaluate("() => document.getElementById('oid-pick-all').indeterminate")
        and "1 seleccionado" in page.inner_text("#oid-pick-count"),
        "one row: partial state and «1 seleccionado»",
    )
    page.click("#oid-pick-all")
    ok(
        page.locator(".oid-pick:checked").count() == rows
        and f"{rows} seleccionados" in page.inner_text("#oid-pick-count")
        and not page.is_disabled("#oid-probe-btn"),
        f"header: the {rows} rows of the page selected, button enabled",
    )
    page.click("#oid-pick-all")
    ok(page.locator(".oid-pick:checked").count() == 0, "header cleared: nothing selected")
    ok(
        "Reintentar" in body or "Importar una MIB" in body or "Probar un OID" in body,
        "the existing mechanisms stay reachable from the gap",
    )
    shot(page, "1-brecha")

    # a scalar OID on the nodes of the gap
    probe(page, f"{BASE}{gap}", "1.3.6.1.2.1.1.3.0", "Uptime prueba", unit="ticks")
    ok(f"/bulk/{batch}/oid/" in page.url, "the probe page opens with its progress")
    wait_done(page, "main", "nodos consultados.")
    body = page.inner_text("main")
    ok(
        "lectura válida" in body and "timeout" not in body,
        "every node of the group gave a valid read",
    )
    ok(
        "1.3.6.1.2.1.1.3.0" in body and "ticks" in body and "numérico" in body,
        "per node: the OID asked, the unit and the detected type",
    )
    shot(page, "2-prueba-escalar")
    page.click('button:has-text("Revisar la activación")')
    page.wait_for_load_state()
    body = page.inner_text("main")
    ok(
        "ítem(s) nuevo(s)" in body and "cada 60 s" in body and "Uptime prueba" in body,
        "the review shows nodes, metric, unit, interval and the new / already active counts",
    )
    shot(page, "3-revision")
    page.click('button:has-text("Confirmar y activar")')
    page.wait_for_load_state()
    ok(
        "/verify" in page.url and "esperando primera muestra" in page.inner_text("main"),
        "after activating: waiting for the first sample",
    )
    shot(page, "4-verificar-esperando")
    verify_url = page.url.split("?")[0]
    deadline = time.time() + 180
    measuring = 0
    while time.time() < deadline:
        page.goto(verify_url)
        m = re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', page.content()
        )
        measuring = int(m.group(1)) if m else 0
        if measuring > 0:
            break
        time.sleep(10)
    ok(measuring > 0, f"{measuring} item(s) «midiendo» with a valid sample taken after activation")
    shot(page, "5-verificar-midiendo")

    # an OID the nodes do not have
    probe(page, f"{BASE}{gap}", "1.3.6.1.4.1.99999.1.0", "OID inexistente")
    wait_done(page, "main", "nodos consultados.")
    body = page.inner_text("main")
    ok("OID ausente" in body, "an absent OID is told apart from a valid read")
    ok("Ningún nodo tuvo una lectura válida" in body, "nothing to activate when no node answered")

    # a table whose indexes differ per node, instances named by ifDescr
    probe(
        page,
        f"{BASE}{gap}",
        "1.3.6.1.2.1.2.2.1.8",
        "Estado de interfaz",
        name_oid="1.3.6.1.2.1.2.2.1.2",
    )
    wait_done(page, "main", "nodos consultados.")
    body = page.inner_text("main")
    ok("instancia(s)" in body, "a table column lists its instances per node")
    boxes = page.locator("input.oid-inst")
    ok(boxes.count() > 4, f"{boxes.count()} instances found across the nodes")
    first_node_boxes = page.locator("details input.oid-inst[data-node]").evaluate_all(
        "els => [...new Set(els.map(e => e.dataset.node))]"
    )
    counts = [page.locator(f'input.oid-inst[data-node="{n}"]').count() for n in first_node_boxes]
    ok(len(set(counts)) > 1, f"the instances differ per node ({counts})")
    page.click(f"input[data-pick-all='input.oid-inst[data-node=\"{first_node_boxes[0]}\"]']")
    ok(
        page.locator(f'input.oid-inst[data-node="{first_node_boxes[0]}"]:checked').count()
        == counts[0],
        "«todas las instancias» of one node selects its instances only",
    )
    shot(page, "6-tabla")
    page.click('button:has-text("Revisar la activación")')
    page.wait_for_load_state()
    body = page.inner_text("main")
    ok(
        re.search(r"\b\d+ ítem\(s\) nuevo\(s\)", body) is not None,
        "the table review counts the instances to activate",
    )
    shot(page, "7-revision-tabla")
    page.click('button:has-text("Confirmar y activar")')
    page.wait_for_load_state()
    rows_first = page.locator("tbody tr").count()
    ok(rows_first >= counts[0], f"verification lists the {rows_first} activated instances")
    # reviewing the same selection again: nothing new, the instances already active are not duplicated
    page.click('a:has-text("Resultados de la prueba")')
    page.wait_for_load_state()
    page.click(f"input[data-pick-all='input.oid-inst[data-node=\"{first_node_boxes[0]}\"]']")
    page.click('button:has-text("Revisar la activación")')
    page.wait_for_load_state()
    body = page.inner_text("main")
    m = re.search(r"\b(\d+) ítem\(s\) nuevo\(s\) · (\d+) ya activo\(s\)", body)
    ok(
        m is not None and m.group(1) == "0" and int(m.group(2)) >= counts[0],
        f"activating again: 0 new, {m.group(2) if m else '?'} already active (no duplicates)",
    )
    ok(
        page.is_disabled('button:has-text("Confirmar y activar")'),
        "with nothing new the confirmation button is disabled",
    )
    shot(page, "8-revision-repetida")

    # a node that does not answer (another credential, set from its own page): a timeout
    page.goto(f"{BASE}/inventory/nodes?q=172.31.10.17")
    page.locator("#nodes-table tbody tr").filter(has_text="172.31.10.17").locator(
        "a.node-name"
    ).click()
    page.wait_for_load_state()
    page.click("#node-edit-card summary")
    page.select_option('select[name="snmp_credential_id"]', label="zt-browser-oid-bad (v2c)")
    page.click('#node-edit button:has-text("Guardar cambios")')
    page.wait_for_url(re.compile(r"saved=1"))
    page.wait_for_load_state()
    probe(page, f"{BASE}{gap}", "1.3.6.1.2.1.1.3.0", "Uptime con un nodo sin respuesta")
    wait_done(page, "main", "nodos consultados.")
    body = page.inner_text("main")
    ok(
        "lectura válida" in body and "OID ausente" in body,
        "one group: a valid read and an absent OID (the vrp_ne05e recording has no sysUpTime), told apart",
    )
    # the node that stopped answering (another credential) is a timeout: find it in the «pendiente» column
    pending_gap = None
    deadline = time.time() + 120
    while time.time() < deadline and pending_gap is None:
        page.goto(f"{BASE}/m/discovery/bulk/{batch}/review")
        hrefs = page.locator('a[href*="kind=pending"]').evaluate_all(
            "els => els.map(e => e.getAttribute('href'))"
        )
        pending_gap = hrefs[0] if hrefs else None
        if pending_gap is None:
            time.sleep(5)
    ok(
        pending_gap is not None,
        "the node that stopped answering is listed as «pendiente de verificar»",
    )
    probe(page, f"{BASE}{pending_gap}", "1.3.6.1.2.1.1.3.0", "Uptime sin respuesta")
    wait_done(page, "main", "nodos consultados.")
    body = page.inner_text("main")
    ok(
        "timeout" in body and re.search(r"lectura válida: \d", body) is None,
        "the node with the other credential is reported as timeout",
    )
    shot(page, "9-timeout")
    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
