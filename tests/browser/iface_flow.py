# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the interface selection in «Elegir qué monitorear»
against the development stack and the lab nodes (172.31.10.17: aliases, UP and DOWN interfaces;
172.31.10.11: no aliases). Phase 1: import, discovery, criteria (all / filter: UP, include and
exclude texts, any / all, no description), the reviewable list, activation, repeating it, saving
the criteria as a policy. Phase 2 (after an activated interface fell): it is still monitored, its
fall is registered and it is told as already active.
usage: iface_flow.py <phase 1|2> <base_url> <user> <password> <credential_name> <xlsx> <shots_dir>"""

import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

PHASE, BASE, USER, PASSWORD, CRED, XLSX, SHOTS = sys.argv[1:8]
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def see(page: Page) -> str:
    """Press «Ver qué se activaría» and return the text of the confirmation block."""
    page.click('button:has-text("Ver qué se activaría")')
    page.wait_for_load_state()
    return page.inner_text("main")


def counts(text: str) -> tuple[int, int, int]:
    m = re.search(r"se activarían (\d+) ítems en (\d+) nodos", text)
    f = re.search(r"Interfaces: (\d+) nodos · (\d+) interfaces coinciden", text)
    return (int(m.group(1)) if m else -1, int(f.group(1)) if f else 0, int(f.group(2)) if f else 0)


def listing(page: Page) -> str:
    return page.locator("details:has-text('Interfaces que coinciden')").inner_text()


def set_filters(
    page: Page,
    *,
    up: bool,
    include: str = "",
    exclude: str = "",
    mode: str = "any",
    noalias: str = "auto",
    scope: str = "filter",
) -> None:
    page.check(f'input[name="if_scope"][value="{scope}"]')
    page.set_checked('input[name="if_up"]', up)
    page.fill('textarea[name="if_include"]', include)
    page.fill('textarea[name="if_exclude"]', exclude)
    page.select_option('select[name="if_mode"]', mode)
    page.select_option('select[name="if_noalias"]', noalias)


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

    if PHASE == "1":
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
        Path(f"{SHOTS}/batch.txt").write_text(batch)
        deadline = time.time() + 300
        while time.time() < deadline:
            txt = page.inner_text("#import-progress")
            m = re.search(r"completo (\d+) · parcial (\d+) · falló (\d+)", txt)
            if (
                "Terminada" in txt
                and m
                and int(m.group(1)) + int(m.group(2)) + int(m.group(3)) >= 2
            ):
                break
            time.sleep(5)
            page.reload()
        ok(
            "Terminada" in page.inner_text("#import-progress"),
            "the two lab nodes were imported and discovered",
        )

        review = f"{BASE}/m/discovery/bulk/{batch}/review"
        page.goto(review)
        ok(
            page.locator("fieldset#if-panel").count() == 1
            and "Todas las interfaces descubiertas" in page.inner_text("#if-panel"),
            "the Interfaces section offers «Todas las interfaces descubiertas» and «Filtrar interfaces»",
        )
        ok(
            page.is_checked('input[name="if_scope"][value="all"]'),
            "«Todas las descubiertas» is the default",
        )
        page.check('input[name="cap_interfaces__estado"]')
        all_text = see(page)
        n_all = counts(all_text)[2]
        ok(n_all > 40, f"all the discovered interfaces: {n_all}")
        ok(
            "UP" in listing(page)
            and "DOWN" in listing(page)
            and "sin descripción" in listing(page),
            "the list shows UP, DOWN and «sin descripción» interfaces with their name, description and state",
        )
        shot(page, "1-todas")

        # UP only
        set_filters(page, up=True)
        n_up = counts(see(page))[2]
        ok(
            0 < n_up < n_all and "DOWN" not in listing(page),
            f"filter UP: {n_up} interfaces, none DOWN",
        )

        # UP, include Six / Management, exclude VRF / 40GE: the needed ones; the UP excluded by description are out
        set_filters(page, up=True, include="Six\nManagement", exclude="VRF\n40GE")
        text = see(page)
        n_need = counts(text)[2]
        lst = listing(page)
        ok(
            n_need == 3 and "BRAT-PE1-Six_XG0/0/36" in lst and "Management_loopback" in lst,
            f"UP + include «Six, Management» + exclude «VRF, 40GE»: {n_need} interfaces",
        )
        ok(
            "40GE" not in lst
            and "VRF" not in lst
            and "peering" not in lst
            and "sin descripción" not in lst,
            "UP interfaces excluded by description, DOWN ones and (by default) the ones without description are left out",
        )
        ok(counts(text)[1] == 1, "one node matches")
        shot(page, "2-uplinks-up")

        # any / all
        set_filters(page, up=True, include="Six\nXG", mode="all")
        n_all_mode = counts(see(page))[2]
        set_filters(page, up=True, include="Six\nXG", mode="any")
        n_any_mode = counts(see(page))[2]
        ok(
            n_all_mode < n_any_mode,
            f"«todos los textos» ({n_all_mode}) is narrower than «cualquiera» ({n_any_mode})",
        )

        # interfaces without description
        set_filters(page, up=True, include="Six", noalias="include")
        see(page)
        lst = listing(page)
        ok("sin descripción" in lst, "«sin descripción: incluirlas siempre» lists them, marked")
        set_filters(page, up=True, exclude="VRF", noalias="exclude")
        see(page)
        ok(
            "sin descripción" not in listing(page),
            "«sin descripción: excluirlas siempre» drops them",
        )

        # the final selection: needed uplinks, UP, no description left out; and the state the page remembers
        set_filters(page, up=True, include="Six\nManagement", exclude="VRF\n40GE")
        see(page)
        ok(
            page.is_checked('input[name="if_up"]')
            and "Six" in page.input_value('textarea[name="if_include"]'),
            "the criteria stay on the screen after «Ver qué se activaría»",
        )
        page.click('button:has-text("Confirmar y activar")')
        page.wait_for_load_state()
        ok(
            "/results" in page.url and "ítems activados" in page.inner_text("main"),
            "confirming activates the interfaces",
        )
        m = re.search(
            r'<span class="tile-n">(\d+)</span><span class="tile-l">esperando', page.content()
        )
        ok(
            m is not None and int(m.group(1)) == 3,
            "the 3 activated interfaces wait for their first sample",
        )
        shot(page, "3-activadas")

        # repeating: one item per metric and interface
        page.goto(review)
        page.check('input[name="cap_interfaces__estado"]')
        set_filters(page, up=True, include="Six\nManagement", exclude="VRF\n40GE")
        text = see(page)
        ok(
            counts(text)[0] == 0 and "ya estaban activos" in text,
            "activating again: 0 new items, the 3 told as already active (no duplicates)",
        )
        page.click('button:has-text("Confirmar y activar")')  # confirming it again is harmless
        page.wait_for_load_state()
        ok("0 ítems activados" in page.inner_text("main"), "confirming again activates 0 items")
        tiles = [int(x) for x in re.findall(r'<span class="tile-n">(\d+)</span>', page.content())]
        ok(
            sum(tiles) == 3,
            f"still exactly 3 items for the 3 interfaces ({tiles}): one per metric and interface",
        )

        page.goto(review)  # back to the review screen with the same criteria
        page.check('input[name="cap_interfaces__estado"]')
        set_filters(page, up=True, include="Six\nManagement", exclude="VRF\n40GE")
        see(page)
        # the criteria as a reusable policy
        page.fill('input[name="policy_name"]', "zt-b-if uplinks UP")
        page.check('input[name="bind"]')
        page.click('button:has-text("Guardar política")')
        page.wait_for_load_state()
        ok("guardada" in page.inner_text("main"), "the criteria are saved as a reusable policy")
        page.goto(f"{BASE}/policies")
        ok(
            "zt-b-if uplinks UP" in page.inner_text("main"),
            "the policy is listed in «Selección de monitoreo»",
        )
        page.goto(f"{BASE}/policies")
        page.click('a:has-text("zt-b-if uplinks UP")') if page.locator(
            'a:has-text("zt-b-if uplinks UP")'
        ).count() else None
        ok(not errors, f"no JavaScript errors ({errors})")
    else:
        batch = Path(f"{SHOTS}/batch.txt").read_text().strip()
        review = f"{BASE}/m/discovery/bulk/{batch}/review"
        # an activated interface fell after its activation (done between the phases)
        page.goto(f"{BASE}/m/alerting/")
        body = page.inner_text("main")
        ok(
            "Interfaz caída" in body,
            "the fall of the activated interface is registered as an alert",
        )
        shot(page, "4-alerta")
        page.goto(review)
        page.check('input[name="cap_interfaces__estado"]')
        set_filters(page, up=True, include="Six\nManagement", exclude="VRF\n40GE")
        text = see(page)
        ok(
            counts(text)[0] == 0,
            "after the fall the criteria (UP) would not select it again, and nothing is removed",
        )
        set_filters(page, up=False, scope="all")
        see(page)
        lst = listing(page)
        row = page.locator("details:has-text('Interfaces que coinciden') tr:has-text('Six_XG0')")
        ok(
            row.count() == 1 and "DOWN" in row.inner_text(),
            "the interface that fell is listed as DOWN",
        )
        cells = row.locator("td").all_inner_texts()
        ok(
            cells[-1].strip() == "1",
            f"…and still counted as already active ({cells[-1].strip()}): it keeps being monitored",
        )
        shot(page, "5-cayo")
        page.goto(f"{BASE}/m/discovery/bulk/{batch}/results")
        ok(
            re.search(
                r'<span class="tile-n">(\d+)</span><span class="tile-l">(esperando|midiendo|error)',
                page.content(),
            )
            is not None,
            "«Verificar el resultado» keeps following the 3 interfaces",
        )
        ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
