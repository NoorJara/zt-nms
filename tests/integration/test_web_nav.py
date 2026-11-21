"""The rendered menu: groups with <details>, every old URL still linked, the close script served."""

from tests.integration.webtools import cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery", "mibdb", "cli", "topology", "alerting"])


def test_menu_is_grouped_and_keeps_every_url(settings: Settings) -> None:
    cleanup(settings)
    try:
        with client_for(settings, MODULES) as web:
            login(web, make_user(settings, UserRole.ADMIN))
            page = web.get("/inventory/nodes").text
            for group in (
                "Inventario",
                "Monitoreo",
                "Transporte",
                "Operación",
                "Sistema",
            ):
                assert f'<span class="nav-label">{group}</span>' in page, group
            # the independent POP administration is no longer in the menu (ADR-063)
            assert 'href="/inventory/pops"' not in page
            for href in ("/inventory/nodes", "/inventory/pops/map",
                         "/m/discovery/nodes/new", "/m/discovery/bulk", "/inventory/credentials",
                         "/inventory/policies", "/policies", "/m/alerting/", "/m/topology/",
                         "/m/mibdb/", "/m/cli/", "/admin/users", "/admin/audit",
                         "/admin/backups", "/documents", "/m/about/"):  # fmt: skip
                assert f'href="{href}"' in page, href
            assert "/static/js/nav.js" in page
            js = web.get("/static/js/nav.js")
            assert js.status_code == 200
            assert "Escape" in js.text
    finally:
        cleanup(settings)
