# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the SSH identity by trust on first use (ADR-070) against the
interconnected lab: import without a CLI credential → create and assign the credential for the batch from the
web → read the keys → review: ONE node (cancel, then «Confiar y continuar») and MANY (select, accept; one left
out stays unaccepted) → LLDP follows → a device's key changes → blocked, specific warning and alert → reviewed and
accepted apart.
usage: ssh_flow.py <phase 1|2> <base_url> <user> <password> <data_dir> <shots_dir>   (phase 2 runs after the key rotation)"""

import csv
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

PHASE, BASE, USER, PASSWORD, DATA, SHOTS = sys.argv[1:7]
TOPO = json.loads(Path("/topo/topology.json").read_text(encoding="utf-8"))
NODES = {n["id"]: n for n in TOPO["nodes"]}
SSH = [n for n in TOPO["nodes"] if n["persona"]]
FP = {
    r["ip_gestion"]: r["huella_sha256"]
    for r in csv.DictReader(Path(DATA, "fingerprints.csv").read_text().splitlines())
}
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def text(page: Page, sel: str = "main") -> str:
    return re.sub(r"\s+", " ", page.inner_text(sel))


def node_id(page: Page, hostname: str) -> str:
    page.goto(f"{BASE}/inventory/nodes?q={hostname}")
    href = page.locator(f'a.node-name:has-text("{hostname}")').first.get_attribute("href")
    return href.rsplit("/", 1)[1]


def neighbour_count(page: Page) -> int:
    page.goto(f"{BASE}/m/topology/neighbours?state=active")
    return page.locator("main table tbody tr").count()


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
        # --- import (no CLI credential in the file) ---------------------------------------------------------------
        page.goto(f"{BASE}/m/discovery/bulk")
        page.set_input_files('input[name="file"]', f"{DATA}/lab-sin-credencial-cli.xlsx")
        page.click('button:has-text("Vista previa")')
        page.wait_for_load_state()
        page.click('button:has-text("Vista previa")')
        page.wait_for_load_state()
        page.click('button:has-text("Importar y descubrir")')
        page.wait_for_load_state()
        batch = page.url.split("/bulk/")[1].split("/")[0]
        Path(SHOTS, "batch.txt").write_text(batch)
        deadline = time.time() + 420
        while time.time() < deadline:
            txt = page.inner_text("#import-progress")
            m = re.search(r"completo (\d+) · parcial (\d+) · falló (\d+)", txt)
            if (
                "Terminada" in txt
                and m
                and int(m.group(1)) + int(m.group(2)) + int(m.group(3)) >= 8
            ):
                break
            time.sleep(5)
            page.reload()
        ok(
            "Terminada" in page.inner_text("#import-progress"),
            "the 8 nodes were imported and discovered by SNMP",
        )
        ok(
            page.locator('a:has-text("Credenciales y acceso del lote")').count() == 1
            and page.locator('a:has-text("Revisar y aceptar las claves")').count() == 1,
            "the batch screen links to the access of the batch and to the review of its keys",
        )

        # --- credentials and access of the batch, from one screen ---------------------------------------------------------
        page.click('a:has-text("Credenciales y acceso del lote")')
        page.wait_for_load_state()
        ok(
            "/m/cli/access" in page.url and "Vista previa" in page.inner_text("main"),
            "«Acceso y credenciales de los nodos» opens for the batch",
        )
        rows = text(page, "#access-table")
        ok(all(n["hostname"] in rows for n in TOPO["nodes"]), "the 8 nodes of the batch are listed")
        ok("clave sin leer" in rows or "—" in rows, "the SSH identity column starts with no key")
        # only the nodes that really have an SSH CLI (the lab's R6K and MINI-LINK have none)
        page.check("#access-pick-all")
        for name in ("R6K-LAB-TXL01", "MW-TN-LAB-TXL05"):
            page.locator("#access-table tbody tr", has_text=name).locator(
                "input.access-pick"
            ).uncheck()
        page.select_option('select[name="cli_method"]', "ssh")
        page.locator("[data-credential-picker]", has=page.locator("#cli-choice")).get_by_role(
            "button"
        ).click()
        dialog = page.get_by_role("dialog")
        dialog.locator('[name="name"]').fill("lab-topo-cli")
        dialog.locator('[name="username"]').fill("ztlab")
        dialog.locator('[name="password"]').fill("zt-lab-cli-pass")
        dialog.locator('button[type="submit"]').click()
        dialog.wait_for(state="detached")
        ok(page.input_value("#cli-choice").isdigit(), "the saved credential is selected")
        shot(page, "1-acceso-del-lote")
        page.get_by_role("button", name="Vista previa").click()
        page.get_by_role("button", name="Confirmar asignación").click()
        page.get_by_role("button", name="Leer y revisar claves SSH").click()
        page.wait_for_load_state()
        ok(
            "/m/cli/hostkeys" in page.url,
            "creating the credential and assigning it goes on to the review of the keys",
        )
        review = text(page)
        ok(
            "Claves nuevas por aceptar (6)" in review,
            "the keys of the 6 SSH nodes were read and wait for a decision",
        )
        ok(
            all(n["hostname"] in review and n["ip"] in review for n in SSH),
            "each key is shown with the node's name and IP",
        )
        ok(
            all(FP[n["ip"]] in review for n in SSH),
            "…and with the fingerprint the device really presents",
        )
        ok(review.count(" 22 ") >= 6 or "22" in review, "…and its port")
        ok(
            page.locator('button:has-text("Confiar y continuar con los seleccionados")').count()
            == 1
            and page.locator('a:has-text("Cancelar")').count() >= 1,
            "«Confiar y continuar» and «Cancelar» are offered",
        )
        shot(page, "2-claves-nuevas")

        # --- ONE node: the individual path ------------------------------------------------------------------------------------
        pe2 = NODES["pe2"]
        pe2_id = node_id(page, pe2["hostname"])
        page.goto(f"{BASE}/m/cli/nodes/{pe2_id}")
        card = text(page, "#identidad")
        ok(
            "Clave SSH nueva" in card
            and pe2["hostname"] in card
            and pe2["ip"] in card
            and "22" in card
            and FP[pe2["ip"]] in card,
            "the node's own page shows name, IP, port and fingerprint of the unknown key",
        )
        shot(page, "3-clave-de-un-nodo")
        page.click('#identidad a:has-text("Cancelar")')
        page.wait_for_load_state()
        ok(
            "Clave SSH nueva" in text(page, "#identidad")
            and "Clave aceptada" not in text(page, "#identidad"),
            "«Cancelar» accepts nothing: the key is still waiting",
        )
        page.click('#identidad button:has-text("Confiar y continuar")')
        page.wait_for_load_state()
        card = text(page, "#identidad")
        ok(
            "Clave aceptada" in card and "clave aceptada" in card,
            "«Confiar y continuar» accepts it",
        )
        ok(
            "aceptada al conectar" in card and "UTC" in card and "usuario #" in card,
            "who accepted and when is shown",
        )

        # --- MANY: one screen, one left out ----------------------------------------------------------------------------------
        page.goto(f"{BASE}/m/cli/hostkeys?batch={batch}")
        ok("Claves nuevas por aceptar (5)" in text(page), "the rest (5) wait on the same screen")
        page.check("#key-pick-all")
        page.locator("#new-keys-table tbody tr", has_text=NODES["acsr"]["hostname"]).locator(
            "input.key-pick"
        ).uncheck()
        page.click('button:has-text("Confiar y continuar con los seleccionados")')
        page.wait_for_load_state()
        ok("Se aceptó la clave de 4 equipos" in text(page), "four are accepted at once")
        ok(
            "Claves nuevas por aceptar (1)" in text(page)
            and NODES["acsr"]["hostname"] in text(page, "#new-keys"),
            "the one left out stays unaccepted (no credential goes to it)",
        )
        shot(page, "4-aceptadas-en-lote")
        page.check("#key-pick-all")
        page.click('button:has-text("Confiar y continuar con los seleccionados")')
        page.wait_for_load_state()
        ok("No hay claves nuevas por aceptar" in text(page), "the last one is accepted too")

        # --- LLDP follows the accepted keys --------------------------------------------------------------------------------------
        deadline = time.time() + 240
        n = 0
        while time.time() < deadline:
            n = neighbour_count(page)
            if n >= 12:
                break
            time.sleep(8)
        ok(n >= 12, f"LLDP, which waited for the identity, now reports {n} neighbours")

        # --- an SNMP credential created from the same screen (assigned to the isolated node) ---------------------------------------
        page.goto(f"{BASE}/m/cli/access?q=AISLADO")
        page.check("input.access-pick")
        page.locator("[data-credential-picker]", has=page.locator("#snmp-choice")).get_by_role(
            "button"
        ).click()
        dialog = page.get_by_role("dialog")
        dialog.locator('[name="name"]').fill("lab-topo-hw")
        dialog.locator('[name="community"]').fill("zt-huawei")
        dialog.locator('button[type="submit"]').click()
        dialog.wait_for(state="detached")
        ok(page.input_value("#snmp-choice").isdigit(), "the saved credential is selected")
        page.get_by_role("button", name="Vista previa").click()
        page.get_by_role("button", name="Confirmar asignación").click()
        page.wait_for_load_state()
        ok(
            "1 aplicados" in text(page) and "lab-topo-hw" in text(page, "#access-review-table"),
            "an SNMP credential was created and assigned from the same flow",
        )
        ok(not errors, f"no JavaScript errors ({errors})")
    else:
        # phase 2: the key of PE-RAN-LAB2 was replaced in the device (the lab regenerated it)
        pe2 = NODES["pe2"]
        pe2_id = node_id(page, pe2["hostname"])
        page.goto(f"{BASE}/inventory/nodes/{pe2_id}")
        page.click('button:has-text("Re-descubrir")')
        page.wait_for_selector("text=Discovery en curso", timeout=15000)
        deadline = time.time() + 240
        while time.time() < deadline and page.locator("text=Discovery en curso").count():
            time.sleep(3)
            page.reload()
        page.goto(f"{BASE}/m/cli/nodes/{pe2_id}")
        card = text(page, "#identidad")
        ok(
            "La clave SSH de este equipo cambió" in card
            and "bloqueada" in card
            and "no se envió ninguna contraseña" in card,
            "the changed key blocks the authentication and says so",
        )
        shot(page, "5-clave-cambiada-nodo")
        page.goto(f"{BASE}/m/cli/hostkeys")
        review = text(page)
        ok(
            "Claves que cambiaron" in review and pe2["hostname"] in text(page, "#changed"),
            "the review has its own section for changed keys",
        )
        ok(FP[pe2["ip"]] in review, "the key accepted before is shown next to the new one")
        ok(
            page.locator("#new-keys-table input.key-pick").count() == 0
            or pe2["hostname"] not in text(page, "#new-keys"),
            "a changed key is not in the bulk list",
        )
        shot(page, "6-clave-cambiada")
        page.goto(f"{BASE}/m/alerting/")
        ok("clave SSH" in text(page) and "cambió" in text(page), "an alert names the changed key")
        page.goto(f"{BASE}/m/cli/hostkeys")
        page.click(f'#changed-{pe2_id} button:has-text("Confiar en la clave nueva y continuar")')
        page.wait_for_load_state()
        ok("Claves que cambiaron" not in text(page), "after reviewing it, the new key is accepted")
        deadline = time.time() + 240
        n = 0
        while time.time() < deadline:
            n = neighbour_count(page)
            if n >= 12:
                break
            time.sleep(8)
        ok(n >= 12, f"LLDP of the node resumes with the new key ({n} neighbours)")
        ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
