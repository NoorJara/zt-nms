# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the identification and layout of Inventario → Nodos, Alertas
and Eventos at 1165 px (the operator's screen), a wide desktop and a phone: no horizontal scroll, full
long names / models / versions visible, name first and IP second («nombre pendiente» when there is no valid
name), the node's links, the Catálogo link and the bulk actions reachable, and the mass selection working.
usage: ident_flow.py <base_url> <user> <password> <data_dir> <shots_dir>"""

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

BASE, USER, PASSWORD, DATA, SHOTS = sys.argv[1:6]
D = json.loads(Path(DATA, "names.json").read_text())
CHECKS: list[str] = []
SIZES = {"1165": (1165, 900), "wide": (1920, 1080), "phone": (390, 844)}


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def overflow(page: Page) -> dict[str, int]:
    return page.evaluate(
        """() => ({
          doc: document.documentElement.scrollWidth - window.innerWidth,
          wrap: Math.max(0, ...[...document.querySelectorAll('.table-wrap')].map(e => e.scrollWidth - e.clientWidth)),
          clipped: [...document.querySelectorAll('.node-name, .node-ip, td, th')].filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible').length,
          small: Math.min(...[...document.querySelectorAll('.table.fit td')].map(e => parseFloat(getComputedStyle(e).fontSize))),
        })"""
    )


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors: list[str] = []
    for label, (w, h) in SIZES.items():
        page = browser.new_page(viewport={"width": w, "height": h})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/login")
        page.fill('input[name="username"]', USER)
        page.fill('input[name="password"]', PASSWORD)
        page.click('button[type="submit"]')
        page.wait_for_load_state()

        # --- Inventario → Nodos ------------------------------------------------------------------------------
        page.goto(f"{BASE}/inventory/nodes?q=198.18.240&per_page=50")
        o = overflow(page)
        ok(o["doc"] <= 0 and o["wrap"] <= 0, f"[{label}] Nodos: no horizontal scroll ({o})")
        ok(o["clipped"] == 0, f"[{label}] Nodos: nothing is clipped (long texts wrap)")
        ok(o["small"] >= 13, f"[{label}] Nodos: readable font size ({o['small']:.1f}px)")
        text = re.sub(r"\s+", " ", page.inner_text("#nodes-table"))
        ok(
            D["pe"][0]["name"] in text
            and D["csg"][0]["name"] in text
            and D["renamed"]["new"] in text,
            f"[{label}] Nodos: the complete PE, CSG and renamed names are shown",
        )
        ok(
            "V800R021C10SPC600T con parche V800R021SPH101 compilado 20241112" in text
            and "ATN 950B con modulos de 10GE" in text,
            f"[{label}] Nodos: long models and versions are complete",
        )
        first = page.locator("#nodes-table .node-ident", has_text=D["pe"][0]["name"]).first
        ok(
            first.locator(".node-name").inner_text() == D["pe"][0]["name"]
            and first.locator(".node-ip").inner_text() == D["pe"][0]["ip"],
            f"[{label}] Nodos: name first, IP second",
        )
        pend = page.locator("#nodes-table .node-ident", has=page.locator(".node-ip.pending")).first
        ok(
            pend.locator(".node-name").inner_text() == D["pending"]["ip"]
            and pend.locator(".node-ip").inner_text() == "nombre pendiente",
            f"[{label}] Nodos: a node with no valid name shows its IP and «nombre pendiente»",
        )
        ren = page.locator("#nodes-table .node-ident", has_text=D["renamed"]["new"]).first
        ok(
            "sysName: sysname-del-equipo-renombrado" in ren.inner_text(),
            f"[{label}] Nodos: the renamed node shows the operator's name and the discovered sysName apart",
        )
        ok("R/E" in text and "POP" in text, f"[{label}] Nodos: site and its type (R/E, POP)")
        # the node's link opens the node, the Catálogo link and the bulk actions are reachable
        link = first.locator("a.node-name")
        box = link.bounding_box()
        ok(
            box is not None and box["x"] >= 0 and box["x"] + box["width"] <= w + 1,
            f"[{label}] Nodos: the node link is inside the screen",
        )
        cat = page.locator("#nodes-table a:has-text('ítems')").first
        cb = cat.bounding_box()
        ok(
            cb is not None and cb["x"] >= 0 and cb["x"] + cb["width"] <= w + 1,
            f"[{label}] Nodos: «Catálogo» is reachable inside the screen",
        )
        for sel in (
            'button:has-text("Borrar los seleccionados")',
            'button:has-text("Aplicar política a los seleccionados")',
        ):
            b = page.locator(sel).first.bounding_box()
            ok(
                b is not None and b["x"] >= 0 and b["x"] + b["width"] <= w + 1,
                f"[{label}] Nodos: {sel.split('"')[1]} fits the screen",
            )
        flt = page.locator("form[action='/inventory/nodes']").bounding_box()
        ok(
            flt is not None and flt["x"] + flt["width"] <= w + 1,
            f"[{label}] Nodos: the filters fit the width",
        )
        # mass selection still works
        page.click("#node-pick-all")
        total = page.locator(".node-pick").count()
        ok(
            page.locator(".node-pick:checked").count() == total and total >= 14,
            f"[{label}] Nodos: «seleccionar todos» marks the {total} rows",
        )
        page.locator(".node-pick").nth(2).uncheck()
        ok(
            page.eval_on_selector("#node-pick-all", "e => e.indeterminate") is True,
            f"[{label}] Nodos: partial selection shows the partial state",
        )
        page.click("#node-pick-all")
        ok(
            page.locator(".node-pick:checked").count() == total,
            f"[{label}] Nodos: from the partial state it selects the whole page",
        )
        page.click("#node-pick-all")
        ok(
            page.locator(".node-pick:checked").count() == 0,
            f"[{label}] Nodos: it clears the selection",
        )
        if label == "phone":
            display = page.eval_on_selector(
                "#nodes-table tbody tr td:nth-child(2)", "e => getComputedStyle(e).display"
            )
            ok(
                display == "grid",
                f"[{label}] Nodos: on a phone every node is a card with its fields",
            )
            lab = page.eval_on_selector(
                "#nodes-table tbody tr td:nth-child(5)",
                "e => getComputedStyle(e, '::before').content",
            )
            ok("Sistema operativo" in lab, f"[{label}] Nodos: the cards label their fields ({lab})")
            page.locator(".node-pick").first.check()
            ok(
                page.locator(".node-pick:checked").count() == 1,
                f"[{label}] Nodos: the card's own selection box works",
            )
            page.locator(".node-pick").first.uncheck()
        page.screenshot(path=f"{SHOTS}/nodos-{label}.png", full_page=True)
        page.click(f'a.node-name:has-text("{D["pe"][0]["name"]}")')
        page.wait_for_load_state()
        ok(
            f"/inventory/nodes/{D['pe'][0]['id']}" in page.url
            and D["pe"][0]["name"] in page.inner_text("main"),
            f"[{label}] the name link opens that node and its detail shows the same name",
        )

        # --- Alertas ---------------------------------------------------------------------------------------------
        page.goto(f"{BASE}/m/alerting/")
        o = overflow(page)
        ok(
            o["doc"] <= 0 and o["wrap"] <= 0 and o["clipped"] == 0,
            f"[{label}] Alertas: no horizontal scroll, nothing clipped ({o})",
        )
        t = re.sub(r"\s+", " ", page.inner_text("#alerts-table"))
        ok(
            D["pe"][0]["name"] in t and D["pe"][0]["ip"] in t,
            f"[{label}] Alertas: complete node name and IP",
        )
        al = page.locator("#alerts-table a.node-name", has_text=D["pe"][1]["name"]).first
        al.click()
        page.wait_for_load_state()
        ok(
            f"/inventory/nodes/{D['pe'][1]['id']}" in page.url,
            f"[{label}] Alertas: the node name opens the node",
        )
        page.goto(f"{BASE}/m/alerting/")
        page.screenshot(path=f"{SHOTS}/alertas-{label}.png", full_page=True)

        # --- Eventos: the name of the moment, today's name said as such ---------------------------------------------
        page.goto(f"{BASE}/events")
        o = overflow(page)
        ok(
            o["doc"] <= 0 and o["wrap"] <= 0 and o["clipped"] == 0,
            f"[{label}] Eventos: no horizontal scroll, nothing clipped ({o})",
        )
        t = re.sub(r"\s+", " ", page.inner_text("#events-table"))
        ok(
            D["renamed"]["old"] in t and "hoy: " + D["renamed"]["new"] in t,
            f"[{label}] Eventos: the name of the moment and «hoy: …»",
        )
        ok(
            "nombre pendiente" in t,
            f"[{label}] Eventos: a node with no valid name shows «nombre pendiente»",
        )
        page.locator(
            "#events-table a:has-text('evento del nodo antes de renombrarlo')"
        ).first.click()
        page.wait_for_load_state()
        dt = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            D["renamed"]["old"] in dt
            and "nombre registrado en el momento del evento" in dt
            and "hoy el nodo se llama: " + D["renamed"]["new"] in dt,
            f"[{label}] detalle del evento: historical name, labelled, and today's name",
        )
        page.goto(f"{BASE}/events")
        page.screenshot(path=f"{SHOTS}/eventos-{label}.png", full_page=True)

        # --- Inicio: Últimos eventos --------------------------------------------------------------------------------------
        page.goto(f"{BASE}/")
        o = overflow(page)
        ok(o["doc"] <= 0, f"[{label}] Inicio: no horizontal scroll ({o['doc']})")
        ok(
            D["renamed"]["old"] in page.inner_text("ul.events")
            or D["pe"][0]["name"] in page.inner_text("ul.events"),
            f"[{label}] Últimos eventos show the node name",
        )
        page.close()
    ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
