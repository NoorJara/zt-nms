"""Every module reports its own state (ADR-108): passive view, live probe and permissions."""

from tests.integration.test_choose_monitoring import _add
from tests.integration.webtools import cleanup, client_for, login, make_user, run
from ztnms.core import diagnostics
from ztnms.core.config import Settings
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

ALL = ["about", "snmp", "discovery", "mibdb", "cli", "topology", "selfhealth", "datasources",
       "validators", "poller", "alerting", "ai"]  # fmt: skip


def test_every_module_answers_and_only_an_operator_probes(settings: Settings) -> None:
    mods = load_modules(ALL)
    assert [m.name for m in mods.modules if m.selfcheck is None] == []
    cleanup(settings)
    try:
        # the node is added without the CLI stages the helper's drain does not run
        with client_for(settings, load_modules(["about", "snmp", "discovery"])) as c:
            _add(c, settings)
        with client_for(settings, mods) as c:
            token = login(c, make_user(settings, UserRole.VIEWER))
            res = c.get("/api/v1/system/health/modules")
            body = res.json()
            assert res.status_code in (200, 503)
            rows = {r["module"]: r for r in body["modules"]}
            assert sorted(rows) == sorted(ALL)
            assert body["live"] is False
            # none of the checks crashed
            assert [r for r in rows.values() if r["smoke"]["name"] == "autodiagnóstico"] == []
            assert rows["mibdb"]["smoke"]["status"] == diagnostics.OK
            # a healthy install with no operator rules is not a failure
            assert rows["alerting"]["status"] != diagnostics.FAIL
            assert rows["cli"]["smoke"]["status"] == diagnostics.OK
            assert rows["ai"]["smoke"]["status"] == diagnostics.OK
            assert rows["discovery"]["last_ok"]
            assert "no probado ahora" in rows["snmp"]["dependencies"][0]["detail"]
            page = c.get("/m/selfhealth/modules")
            assert page.status_code == 200
            assert ">Probar ahora</button>" not in page.text
            headers = {"X-CSRF-Token": token}
            assert c.post("/api/v1/system/health/modules", headers=headers).status_code == 403

            c.cookies.clear()
            token = login(c, make_user(settings, UserRole.OPERATOR))
            assert c.post("/api/v1/system/health/modules").status_code == 403  # no CSRF token
            res = c.post("/api/v1/system/health/modules", headers={"X-CSRF-Token": token})
            live = {r["module"]: r for r in res.json()["modules"]}
            snmp = live["snmp"]["dependencies"]
            assert [d["status"] for d in snmp if d["name"].startswith("SNMP ")] != []
            assert snmp[0]["status"] == diagnostics.OK  # the lab simulator answers
            assert "community" not in res.text
            page = c.post("/m/selfhealth/modules", data={"csrf_token": token})
            assert page.status_code == 200
            assert "con pruebas de conexión hechas ahora" in page.text
    finally:
        cleanup(settings)


def test_a_check_that_crashes_does_not_hide_the_others(settings: Settings) -> None:
    from dataclasses import replace

    from ztnms.core.db import create_engine, create_session_factory
    from ztnms.core.modules import LoadedModules

    async def boom(ctx):  # type: ignore[no-untyped-def]
        raise RuntimeError("secreto-que-no-debe-salir")

    mods = load_modules(["about", "snmp"])
    broken = LoadedModules(tuple(replace(m, selfcheck=boom) if m.name == "about" else m
                                 for m in mods.modules))  # fmt: skip

    async def go():  # type: ignore[no-untyped-def]
        engine = create_engine(settings, pool_size=2)
        try:
            return await diagnostics.run_all(
                broken, create_session_factory(engine), settings, live=False
            )
        finally:
            await engine.dispose()

    rows = {r["module"]: r for r in run(go())}
    assert rows["about"]["status"] == diagnostics.FAIL
    assert "RuntimeError" in rows["about"]["smoke"]["detail"]
    assert "secreto" not in str(rows)
    assert rows["snmp"]["smoke"]["name"] != "autodiagnóstico"


def test_datasource_check_never_sends_the_stored_secret(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Review B1: «Probar ahora» only opens the port of a data source."""
    import asyncio
    from types import SimpleNamespace

    from ztnms.modules.datasources import selfcheck

    source = SimpleNamespace(
        name="grafo", type="neo4j", uri="bolt://otro-destino:7999", active=True,
        secret_enc=b"x", username="u", last_status="ok", last_error=None,
        last_checked_at=None, last_sync_at=None,
    )  # fmt: skip

    async def fake_sources(*_a, **_k):  # type: ignore[no-untyped-def]
        return [source]

    monkeypatch.setattr(selfcheck.service, "list_sources", fake_sources)

    probed: list[tuple[str, int]] = []

    async def fake_tcp(name, host, port, *a):  # type: ignore[no-untyped-def]
        probed.append((host, port))
        return diagnostics.Check(name, diagnostics.OK, "puerto abierto")

    monkeypatch.setattr(selfcheck, "tcp", fake_tcp)
    assert not hasattr(selfcheck, "SecretBox")
    ctx = SimpleNamespace(db=None, live=True, settings=None)
    asyncio.run(selfcheck.check(ctx))
    assert probed == [("otro-destino", 7999)]


def test_mib_check_needs_the_name_not_just_an_ancestor(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio
    from types import SimpleNamespace
    from typing import ClassVar

    from ztnms.modules.mibdb import selfcheck
    from ztnms.modules.mibdb.resolver import Resolution

    class RootOnly:
        by_oid: ClassVar[dict[tuple[int, ...], None]] = {(1,): None}

        def resolve(self, oid: str) -> Resolution:
            return Resolution(oid, SimpleNamespace(name="iso"), (3,))  # type: ignore[arg-type]

    async def index(_db):  # type: ignore[no-untyped-def]
        return RootOnly()

    monkeypatch.setattr(selfcheck, "get_index", index)
    report = asyncio.run(selfcheck.check(SimpleNamespace(db=None)))  # type: ignore[arg-type]
    assert report.smoke.status == diagnostics.UNKNOWN


def test_ai_check_sees_the_engine_set_by_environment(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio
    from types import SimpleNamespace

    from ztnms.modules.ai import selfcheck

    class Engine:
        async def available(self) -> bool:
            return True

    async def no_row(_db):  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(selfcheck.backend_config, "load", no_row)
    monkeypatch.setattr(selfcheck.backend_config.inference, "backend_from", lambda _s: Engine())
    for live, expected in ((True, diagnostics.OK), (False, diagnostics.UNKNOWN)):
        ctx = SimpleNamespace(db=None, live=live, settings=None)
        report = asyncio.run(selfcheck.check(ctx))  # type: ignore[arg-type]
        assert report.dependencies[0].status == expected


def test_a_read_only_user_does_not_get_the_recorded_failure_text(settings: Settings) -> None:
    from dataclasses import replace

    from ztnms.core.modules import LoadedModules

    async def failed(ctx):  # type: ignore[no-untyped-def]
        return diagnostics.Report(
            diagnostics.Check("x", diagnostics.OK),
            activity="lectura",
            failure="display cpu-usage en 198.18.0.9",
        )

    mods = load_modules(["about", "selfhealth"])
    patched = LoadedModules(tuple(replace(m, selfcheck=failed) for m in mods.modules))
    with client_for(settings, patched) as c:
        login(c, make_user(settings, UserRole.VIEWER))
        for url in ("/api/v1/system/health/modules", "/m/selfhealth/modules"):
            res = c.get(url)
            assert res.status_code == 200
            assert "198.18.0.9" not in res.text
            assert "visible para operadores" in res.text
        c.cookies.clear()
        login(c, make_user(settings, UserRole.OPERATOR))
        assert "198.18.0.9" in c.get("/api/v1/system/health/modules").text
