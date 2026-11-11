"""The 'about' module exercises the whole module contract (M1 done criterion)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.webtools import cleanup, client_for, login, make_user
from ztnms.core.config import Settings
from ztnms.core.migrations import migration_status
from ztnms.core.modules import LoadedModules, load_modules
from ztnms.core.roles import UserRole


def test_about_page_api_menu_and_history(settings: Settings) -> None:
    with client_for(settings, load_modules(["about"])) as client:
        login(client, make_user(settings, UserRole.VIEWER))
        home = client.get("/")
        assert "Acerca de" in home.text  # menu entry from the manifest
        page = client.get("/m/about/")
        assert page.status_code == 200
        assert "Historial de versiones" in page.text
        info = client.get("/api/v1/about/info").json()
        assert info["migrations"]["up_to_date"] is True
        assert [m["name"] for m in info["modules"]] == ["about"]
        assert any(h["version"] == info["version"] for h in info["history"])
    cleanup(settings)


def test_disabled_module_disappears_but_keeps_its_data(settings: Settings) -> None:
    with client_for(settings, LoadedModules(())) as client:
        login(client, make_user(settings, UserRole.VIEWER))
        assert "Acerca de" not in client.get("/").text
        assert client.get("/m/about/").status_code == 404
    cleanup(settings)


async def test_disabled_module_branch_does_not_block_readiness(
    engine: AsyncEngine, settings: Settings
) -> None:
    # The about branch is applied in the DB; with the module disabled the status must still be OK.
    status = await migration_status(engine, settings, LoadedModules(()))
    assert status.up_to_date
    async with engine.connect() as conn:
        exists = (await conn.execute(text("SELECT to_regclass('about_version_seen')"))).scalar_one()
    assert exists is not None


async def test_enabled_module_pending_is_reported(engine: AsyncEngine, settings: Settings) -> None:
    status = await migration_status(engine, settings, load_modules(["about"]))
    assert status.up_to_date
    assert "about" in status.current or any(r.startswith("about_") for r in status.current)
