"""The import screen shows the closed vocabulary of options per category, with what the profiles
describe for each (no catalog exists yet, so nothing is «found»)."""

from tests.integration.webtools import cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


def test_each_category_shows_its_options_in_plain_spanish(settings: Settings) -> None:
    cleanup(settings)
    try:
        with client_for(settings, MODULES) as web:
            login(web, make_user(settings, UserRole.OPERATOR))
            page = web.get(
                "/policies/new"
            ).text  # the shared table (no longer on the import screens)
            for label in (
                "CPU",
                "RAM",
                "Temperatura",
                "Voltaje",
                "Velocidad de ventiladores",
                "Uptime",
            ):
                assert f"> {label}" in page, label
            assert 'name="pick_base_cpu" value="1" checked' in page  # ★ options start ticked
            assert 'name="pick_base_temperatura" value="1" checked' not in page
            assert 'name="picks_interfaces"' in page
            assert "Estado de ventiladores" in page  # Ambiente
            assert "otros de esta categoría" in page
            assert "cpu.usage" not in page  # no technical keys
    finally:
        cleanup(settings)
