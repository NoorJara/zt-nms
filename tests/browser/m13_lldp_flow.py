"""Check an observed alternate path on the persistent demo in one operator session.

The host owns the simulator lock and changes L2. Exchange phase markers through
/shots so the browser has no access to Docker or the repository's credentials.
"""

import json
import re
import time
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE = "http://127.0.0.1:8496"
SHOTS = Path("/shots")
PE1, PE2, ATN = "PE-RAN-LAB1", "PE-RAN-LAB2", "CSG-ATN-LAB-TXL03"
L2 = {(PE1, "GigabitEthernet0/8/1"), (ATN, "GigabitEthernet0/2/0")}
ALTERNATIVE = [
    (PE1, "GigabitEthernet0/8/0", PE2, "GigabitEthernet0/3/4"),
    (PE2, "GigabitEthernet0/3/5", ATN, "GigabitEthernet0/2/1"),
]


def neighbours(page: Page) -> list[dict]:
    response = page.request.get(f"{BASE}/api/v1/topology/lldp")
    assert response.ok, response.status
    return response.json()["neighbours"]


def wait_rows(page: Page, state: str, timeout: int = 100) -> set[int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = [r for r in neighbours(page) if (r["node"], r["local_if"]) in L2]
        if len(rows) == 2 and all(r["state"] == state for r in rows):
            return {r["id"] for r in rows}
        time.sleep(1)
    raise AssertionError(f"L2 did not reach {state}: {rows}")


def refresh(page: Page, name: str, unaffected_port: str) -> None:
    def observation() -> dict:
        return next(
            r for r in neighbours(page) if r["node"] == name and r["local_if"] == unaffected_port
        )

    previous = observation()
    page.goto(f"{BASE}/m/topology/neighbours?node_id={previous['node_id']}")
    page.get_by_role("button", name="Refrescar LLDP de este nodo ahora").click()
    expect(page.get_by_text("Refresco en cola", exact=False)).to_be_visible()
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if observation()["last_seen_at"] > previous["last_seen_at"]:
            return
        time.sleep(1)
    raise AssertionError(f"LLDP refresh did not finish for {name}")


def verify_panel(page: Page, phase: str, state: str, oper: str) -> None:
    page.goto(f"{BASE}/m/topology/")
    picker = page.locator("#topo-elements")
    option = picker.locator("option").filter(has_text="GigabitEthernet0/8/1")
    option = option.filter(has_text="GigabitEthernet0/2/0")
    expect(option).to_have_count(1, timeout=20000)
    page.locator("#topo-picker-menu > summary").click()
    picker.select_option(option.get_attribute("value"))
    page.get_by_role("button", name="Ver detalle").click()
    detail = page.locator("#detail")
    expect(detail).to_contain_text(f"LLDP {state}", timeout=30000)
    status = detail.get_by_role("row").filter(has_text="Oper / admin").locator("td")
    expect(status).to_have_text(
        [re.compile(rf"^{oper}\s*/", re.I), re.compile(rf"^{oper}\s*/", re.I)]
    )
    detail.get_by_role("button", name="Buscar otro camino LLDP").click()
    expect(detail).to_contain_text("Camino observado de 2 saltos", timeout=15000)
    expect(detail).to_contain_text("La ruta del servicio", ignore_case=True)
    hops = detail.locator(".link-alternative li")
    rendered = [re.split(r"\s+", r.strip()) for r in hops.all_inner_texts()]
    expected = [[source, port, "↔", target, remote] for source, port, target, remote in ALTERNATIVE]
    reversed_expected = [[d, e, "↔", a, b] for a, b, _, d, e in reversed(expected)]
    assert rendered in (expected, reversed_expected), rendered
    page.screenshot(path=SHOTS / f"{phase}.png", full_page=True)
    print(
        f"PASS {phase}: L2 {state}, SNMP {oper} en ambos extremos, alternativa L1 + L3", flush=True
    )
    (SHOTS / f"{phase}.ok").touch()


def wait_host(phase: str) -> None:
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if (SHOTS / f"{phase}.host").exists():
            return
        time.sleep(0.2)
    raise AssertionError(f"Host did not authorize phase {phase}")


credentials = json.loads(Path("/auth/account.json").read_text())
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    print(f"Chromium {browser.version}", flush=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{BASE}/login")
    page.locator('[name="username"]').fill(credentials["user"])
    page.locator('[name="password"]').fill(credentials["password"])
    page.locator('main button[type="submit"]').click()
    expect(page).not_to_have_url(re.compile(r"/login"))
    baseline = wait_rows(page, "active")
    verify_panel(page, "01-disponible", "activo", "up")
    wait_host("02-caida")
    for _ in range(2):
        refresh(page, PE1, "GigabitEthernet0/8/0")
        refresh(page, ATN, "GigabitEthernet0/2/1")
    assert wait_rows(page, "stale") == baseline
    verify_panel(page, "02-caida", "perdido", "down")
    wait_host("03-recuperado")
    refresh(page, PE1, "GigabitEthernet0/8/0")
    refresh(page, ATN, "GigabitEthernet0/2/1")
    assert wait_rows(page, "active") == baseline
    verify_panel(page, "03-recuperado", "activo", "up")
    print("PASS L2 conserva ambos IDs LLDP y recupera los dos puertos", flush=True)
