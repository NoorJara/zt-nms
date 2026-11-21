# ruff: noqa: E501
"""Real-browser run (Chromium via Playwright) of the interconnected lab. Phase 1: import the Excel from the web,
review the columns, confirm, SNMP discovery, SSH identity of the lab devices by the existing procedure
(CLI > Identidad SSH > Importar), LLDP, choose what to monitor, verify samples, open the topology. Phase 2 (a link is
down): both ends show it. Phase 3 (back up): the same neighbours, nothing duplicated.
usage: topo_flow.py <phase 1|2|3> <base_url> <user> <password> <shots_dir>"""

import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

PHASE, BASE, USER, PASSWORD, SHOTS = sys.argv[1:6]
VERIFY_ALERTS = "--verify-alerts" in sys.argv[6:]
TOPO = json.loads(Path("/topo/topology.json").read_text(encoding="utf-8"))
NODES = {n["id"]: n for n in TOPO["nodes"]}
CHECKS: list[str] = []


def ok(cond: bool, what: str) -> None:
    CHECKS.append(("PASS " if cond else "FAIL ") + what)
    if not cond:
        print("\n".join(CHECKS))
        sys.exit(1)


def shot(page: Page, name: str) -> None:
    page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def expected_rows() -> set[tuple[str, str, str, str]]:
    """(node, local port, neighbour, remote port) of every neighbour the plan says an end must show."""
    out = set()
    for link in TOPO["links"]:
        for mine, other in (("a", "b"), ("b", "a")):
            if link[mine]["lldp"]:
                me, peer = NODES[link[mine]["node"]], NODES[link[other]["node"]]
                out.add((me["hostname"], link[mine]["port"], peer["hostname"], link[other]["port"]))
    return out


def neighbour_rows(page: Page, state: str = "") -> set[tuple[str, str, str, str]]:
    page.goto(f"{BASE}/m/topology/neighbours" + (f"?state={state}" if state else ""))
    rows = set()
    for tr in page.locator("main table tbody tr").all():
        cells = [c.inner_text().strip().split("\n")[0].strip() for c in tr.locator("td").all()]
        if len(cells) >= 5:
            rows.add((cells[1], cells[2], cells[3].replace("desconocido", "").strip(), cells[4]))
    return rows


def graph(page: Page, isolated: bool = True) -> dict:
    return page.evaluate(
        "async (iso) => (await fetch('/api/v1/topology/graph' + (iso ? '?isolated=1' : ''), {credentials: 'same-origin'})).json()",
        isolated,
    )


def edges_by_ports(g: dict) -> dict[frozenset, dict]:
    label = {n["data"]["id"]: n["data"]["label"] for n in g["elements"]["nodes"]}
    out = {}
    for e in g["elements"]["edges"]:
        d = e["data"]
        if d["kind"] != "lldp":
            continue
        out[
            frozenset({(label[d["source"]], d["source_if"]), (label[d["target"]], d["target_if"])})
        ] = d
    return out


def planned_edges() -> dict[str, frozenset]:
    out = {}
    for link in TOPO["links"]:
        a, b = link["a"], link["b"]
        out[link["id"]] = frozenset(
            {(NODES[a["node"]]["hostname"], a["port"]), (NODES[b["node"]]["hostname"], b["port"])}
        )
    return out


def wait_status(page: Page, text: str, seconds: int = 40) -> str:
    """The topology page reports the visible nodes and links in #topo-status when the graph is drawn."""
    deadline = time.time() + seconds
    status = ""
    while time.time() < deadline:
        page.get_by_label("Capas del mapa").click()
        page.uncheck('input[name="isolated"]')
        status = page.inner_text("#topo-status")
        if text in status:
            break
        time.sleep(1)
    return status


def wait_state(page: Page, link: frozenset, wanted, seconds: int = 480) -> tuple[dict, float]:
    """The state of a link on the topology follows the poller's reading of the ports (every few minutes):
    wait until it is what we expect. Returns the edges and the seconds it took."""
    start = time.time()
    edges: dict = {}
    while time.time() - start < seconds:
        edges = edges_by_ports(graph(page))
        if link in edges and wanted(edges[link]["state"]):
            break
        time.sleep(20)
    return edges, time.time() - start


def verify_alert(page: Page, *, resolved: bool) -> None:
    path = "/m/alerting/?view=history" if resolved else "/m/alerting/"
    alert = (
        page.get_by_role("link")
        .filter(has_text="Interfaz caída")
        .filter(has_text="GigabitEthernet0/8/1")
    )
    for _ in range(12):
        page.goto(BASE + path)
        if alert.count():
            break
        time.sleep(2)
    ok(alert.count() == 1, f"L2 interface alert is {'resolved' if resolved else 'active'}")
    alert.click()
    timeline = page.get_by_role("heading", name="Línea de tiempo").locator("..")
    ok(timeline.get_by_text("opened", exact=True).count() == 1, "alert history records the opening")
    if resolved:
        ok(
            timeline.get_by_text("resolved", exact=True).count() == 1,
            "alert history records automatic recovery",
        )
    shot(page, "10b-alerta-recuperada" if resolved else "9b-alerta-abierta")


def rediscover(page: Page, name: str) -> None:
    page.goto(f"{BASE}/inventory/nodes?q={name}")
    page.click(f'a.node-name:has-text("{name}")')
    page.wait_for_load_state()
    page.click('button:has-text("Re-descubrir")')
    page.wait_for_selector("text=Discovery en curso", timeout=15000)
    deadline = time.time() + 240
    while time.time() < deadline and page.locator("text=Discovery en curso").count():
        time.sleep(3)
        page.reload()
    ok(page.locator("text=Discovery en curso").count() == 0, f"discovery of {name} finished")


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
    want = expected_rows()
    planned = planned_edges()

    if PHASE == "1":
        # --- import the Excel from the web ------------------------------------------------------------------
        page.get_by_text("Inventario", exact=True).click()
        page.get_by_role("link", name="Nodos", exact=True).click()
        page.get_by_role("link", name="Importar nodos", exact=True).click()
        page.set_input_files('input[name="file"]', "/import/lab-topologia.xlsx")
        page.click('button:has-text("Vista previa")')
        page.wait_for_load_state()
        ok("/bulk/map/" in page.url, "the Excel goes to the column mapping")
        sel = {
            k: page.eval_on_selector(
                f'select[name="map_{k}"]', "e => e.options[e.selectedIndex].text"
            )
            for k in (
                "ip",
                "nombre",
                "pop",
                "rol",
                "tipo_nodo",
                "modelo",
                "perfil",
                "cred_cli",
                "protocolo",
            )
        }
        ok(
            sel["ip"] == "ip_gestion"
            and sel["nombre"] == "nodo"
            and sel["pop"] == "sitio"
            and sel["perfil"] == "credencial_snmp_primaria"
            and sel["cred_cli"] == "credencial_cli_primaria",
            f"the columns were recognised without manual mapping ({sel})",
        )
        shot(page, "1-columnas")
        page.click('button:has-text("Vista previa")')
        page.wait_for_load_state()
        text = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            all(n["hostname"] in text and n["ip"] in text for n in TOPO["nodes"]),
            "the preview lists the 8 lab nodes with their IP and name",
        )
        ok(text.count("se agregará") >= 8, "the 8 rows are new nodes to add")
        shot(page, "2-vista-previa")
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
            "the import finished and the 8 nodes were discovered by SNMP",
        )
        shot(page, "3-importado")
        # identity and vendors from the nodes list (long names are complete, name first and IP second)
        page.goto(f"{BASE}/inventory/nodes?q=172.31.10.11")
        lst = re.sub(r"\s+", " ", page.inner_text("#nodes-table"))
        ok(all(n["hostname"] in lst for n in TOPO["nodes"]), "Inventario → Nodos shows the 8 names")
        ok(
            lst.count("Huawei") >= 5 and "Ericsson" in lst and "Raisecom" in lst,
            "each family was identified by itself (Huawei, Ericsson, Raisecom)",
        )
        shot(page, "4-nodos")

        page.get_by_role("link", name="Importar nodos", exact=True).click()
        page.set_input_files('input[name="file"]', "/import/lab-topologia.csv")
        page.get_by_role("button", name="Vista previa", exact=True).click()
        if "/bulk/map/" in page.url:
            page.get_by_role("button", name="Vista previa", exact=True).click()
        text = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            "0 por agregar" in text and "8 duplicados" in text,
            "re-importing the plan as CSV shows eight existing nodes",
        )
        ok(
            page.get_by_role("button", name="Importar y descubrir").count() == 0,
            "there are no new nodes to confirm",
        )
        shot(page, "4b-csv-duplicados")

        # --- SSH identity: the fingerprints of the lab by the existing procedure --------------------------------
        page.goto(f"{BASE}/m/cli/hostkeys/import")
        page.check('input[name="source"][value="inventory"]')
        page.set_input_files('input[name="file"]', "/import/lab-topologia-huellas-ssh.csv")
        page.click('button:has-text("Vista previa")')
        page.wait_for_load_state()
        prev = re.sub(r"\s+", " ", page.inner_text("main"))
        ok(
            "6 se aplicarían" in prev,
            "the preview of the fingerprints applies to the 6 devices with CLI",
        )
        page.check('input[name="declare"]')
        page.click('button:has-text("Aplicar")')
        page.wait_for_load_state()
        done = re.sub(r"\s+", " ", page.inner_text("main"))
        ok("6 claves verificadas" in done, "the lab's SSH keys were imported as verified")
        shot(page, "5-huellas")

        # --- LLDP discovered by CLI: neighbours as planned -----------------------------------------------------------
        deadline = time.time() + 240
        got: set = set()
        while time.time() < deadline:
            got = neighbour_rows(page)
            if want <= got:
                break
            time.sleep(8)
        ok(want <= got, f"the neighbours match the plan (missing: {sorted(want - got)[:3]})")
        ok(got == want, f"…and there are no extra neighbours ({sorted(got - want)[:3]})")
        ok(
            not any(r[0] == "CSG-ATN-AISLADO-TXL06" for r in got),
            "the isolated node has no neighbour",
        )
        page.goto(f"{BASE}/m/topology/neighbours")
        shot(page, "6-vecinos")

        # --- choose what to monitor, verify samples ------------------------------------------------------------------
        page.goto(f"{BASE}/m/discovery/bulk/{batch}/review")
        page.check('input[name="cap_interfaces__estado"]')
        page.check('input[name="if_scope"][value="filter"]')
        page.check('input[name="if_up"]')
        page.click('button:has-text("Ver qué se activaría")')
        page.wait_for_load_state()
        ok(
            "se activarían" in page.inner_text("main"),
            "«Elegir qué monitorear» shows what would be activated",
        )
        page.click('button:has-text("Confirmar y activar")')
        page.wait_for_load_state()
        ok("/results" in page.url, "the activation is confirmed")
        deadline = time.time() + 540
        measuring = 0
        while time.time() < deadline:
            html = page.content()
            m = re.search(r'<span class="tile-n">(\d+)</span><span class="tile-l">midiendo', html)
            measuring = int(m.group(1)) if m else 0
            if measuring > 0:
                break
            time.sleep(20)
            page.reload()
        ok(measuring > 0, f"«Verificar el resultado»: {measuring} items already have samples")
        shot(page, "7-muestras")

        # --- the topology ------------------------------------------------------------------------------------------------
        page.goto(f"{BASE}/m/topology/")
        wait_status(page, "enlaces")
        status = page.inner_text("#topo-status")
        ok(
            "7 nodos" in status and "7 enlaces" in status,
            f"the topology shows the 7 connected nodes and the 7 links ({status})",
        )
        page.check('input[name="isolated"]')
        deadline = time.time() + 40
        shown = 7
        while time.time() < deadline:
            m = re.match(r"(\d+) nodos", page.inner_text("#topo-status"))
            shown = int(m.group(1)) if m else 7
            if shown > 7:
                break
            time.sleep(1)
        ok(shown > 7, f"«Mostrar nodos sin vecinos» adds nodes without neighbours ({shown} nodes)")
        ok(page.locator("#cy canvas").count() >= 1, "the graph is drawn")
        g = graph(page)
        if page.locator("#topo-elements").count():
            option = page.locator("#topo-elements optgroup[label=Enlaces] option").first
            label = option.text_content() or ""
            ok(
                "↔" in label and " · " in label,
                "native topology picker lists both node names and ports",
            )
            page.locator("#topo-picker-menu > summary").click()
            page.select_option("#topo-elements", option.get_attribute("value"))
            page.get_by_role("button", name="Ver detalle").focus()
            page.keyboard.press("Enter")
            page.locator("#detail table").first.wait_for(timeout=40000)
            ok(page.locator("#detail").inner_text().strip() != "", "keyboard opens link details")
        shot(page, "8-topologia")
        labels = {n["data"]["label"] for n in g["elements"]["nodes"]}
        ok(
            labels >= {n["hostname"] for n in TOPO["nodes"]},
            "the 8 nodes of the plan are in the graph, the isolated one included",
        )
        iso = next(
            n["data"]["id"]
            for n in g["elements"]["nodes"]
            if n["data"]["label"] == "CSG-ATN-AISLADO-TXL06"
        )
        ok(
            not any(
                iso in (e["data"]["source"], e["data"]["target"]) for e in g["elements"]["edges"]
            ),
            "the isolated node is drawn with no link",
        )
        edges = edges_by_ports(g)
        ok(
            set(edges) == set(planned.values()),
            f"the links and their ports match the plan (extra: {[sorted(x) for x in set(edges) - set(planned.values())][:2]})",
        )
        both = {lid: edges[ports]["both_sides"] for lid, ports in planned.items()}
        ok(
            all(both[lid] for lid in ("L1", "L2", "L3", "L4", "L6"))
            and not both["L5"]
            and not both["L7"],
            f"reciprocal LLDP on L1-L4/L6 and one side only on L5/L7 ({both})",
        )
        ok(
            all(e["state"] in ("ok", "unknown", "warn") for e in edges.values()),
            "no link is shown as down",
        )
        ok(not errors, f"no JavaScript errors ({errors})")
    else:
        # phases 2 and 3: the link L2 is down / up again; the discovery is repeated twice on its two ends
        pe1, atn = NODES["pe1"]["hostname"], NODES["atn"]["hostname"]
        for _ in range(2):
            rediscover(page, pe1)
            rediscover(page, atn)
        l2 = planned["L2"]
        if PHASE == "2":
            active = neighbour_rows(page, "active")
            ok(
                not any(r[0] == pe1 and r[1] == "GigabitEthernet0/8/1" for r in active)
                and not any(r[0] == atn and r[1] == "GigabitEthernet0/2/0" for r in active),
                "both ends no longer show the neighbour of the link that is down",
            )
            page.goto(f"{BASE}/m/topology/neighbours")
            txt = re.sub(r"\s+", " ", page.inner_text("main"))
            ok(
                "perdido" in txt,
                "the lost neighbours are kept and marked «perdido» (history), not deleted",
            )
            ok(
                len(active) == len(want) - 2,
                f"only the neighbours of L2 are gone ({len(active)} of {len(want)})",
            )
            edges, took = wait_state(page, l2, lambda st: st == "down")
            g = graph(page)
            ok(
                edges[l2]["state"] == "down",
                f"the topology shows L2 as down ({edges[l2]['state']}, {took:.0f} s after the discovery: the poller's reading of the ports)",
            )
            ok(
                all(
                    edges[ports]["state"] != "down"
                    for lid, ports in planned.items()
                    if lid != "L2" and ports in edges
                ),
                "the redundant uplink L3 and the other links stay up",
            )
            atn_id = next(
                n["data"]["id"] for n in g["elements"]["nodes"] if n["data"]["label"] == atn
            )
            ok(
                sum(
                    atn_id in (e["data"]["source"], e["data"]["target"])
                    for e in g["elements"]["edges"]
                )
                >= 2,
                "the access node stays connected through its redundant link (and its ACSR)",
            )
            page.goto(f"{BASE}/m/topology/")
            wait_status(page, "enlaces")
            shot(page, "9-enlace-caido")
            if VERIFY_ALERTS:
                verify_alert(page, resolved=False)
        else:
            got = neighbour_rows(page)
            ok(got == want, f"back as planned: the same neighbours ({sorted(want ^ got)[:3]})")
            edges, took = wait_state(page, l2, lambda st: st != "down")
            g = graph(page)
            edges = edges_by_ports(g)
            ok(
                set(edges) == set(planned.values()) and len(g["elements"]["edges"]) == 7,
                "7 links, no duplicates after repeating the discovery",
            )
            ok(
                all(e["state"] != "down" for e in edges.values()),
                f"every link is up again ({took:.0f} s)",
            )
            page.goto(f"{BASE}/m/topology/neighbours")
            rows_all = page.locator("main table tbody tr").count()
            ok(
                rows_all == len(want),
                f"the neighbour table has {rows_all} rows: reactivated, not duplicated",
            )
            shot(page, "10-recuperado")
            if VERIFY_ALERTS:
                verify_alert(page, resolved=True)
        ok(not errors, f"no JavaScript errors ({errors})")
    browser.close()

print("\n".join(CHECKS))
print(f"BROWSER OK: {len(CHECKS)} checks")
