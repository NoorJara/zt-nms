"""M12 / Part 1 (ADR-045): the «Fuentes de datos» tab. Sources are edited from the web, the secret
is stored encrypted and never shown, and a source that does not answer is reported, not fatal."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.webtools import PREFIX, cleanup, client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AuditLog, DataSource
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

SECRET = "zt-neo4j-pw-unit-test"
DEAD = "bolt://127.0.0.1:1"  # nothing listens there: connection refused at once


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    cleanup(settings)
    with client_for(settings, load_modules(["about", "snmp", "datasources"])) as c:
        yield c
    cleanup(settings)


async def _sources(settings: Settings) -> list[DataSource]:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(select(DataSource).where(DataSource.name.like(f"{PREFIX}%")))
            return list(rows.scalars())
    finally:
        await engine.dispose()


async def _audit_text(settings: Settings) -> str:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            rows = await db.execute(select(AuditLog).where(AuditLog.action.like("datasource.%")))
            return " ".join(f"{r.summary} {r.before} {r.after}" for r in rows.scalars())
    finally:
        await engine.dispose()


def _form(token: str, name: str, **extra: str) -> dict[str, str]:
    base = {
        "csrf_token": token, "type": "neo4j", "name": name, "uri": DEAD, "username": "neo4j",
        "secret": SECRET, "cache_ttl_s": "300", "sync_interval_s": "3600", "active": "1",
    }  # fmt: skip
    return {**base, **extra}


def test_create_edit_test_and_delete_a_source(web: TestClient, settings: Settings) -> None:
    token = login(web, make_user(settings, UserRole.ADMIN))
    assert (
        "No hay fuentes" in web.get("/m/datasources/").text
        or PREFIX not in web.get("/m/datasources/").text
    )

    r = web.post("/m/datasources/", data=_form(token, f"{PREFIX}neo"))
    assert r.status_code == 303, r.text
    (src,) = run(_sources(settings))
    assert src.secret_enc is not None
    assert SECRET.encode() not in src.secret_enc  # encrypted at rest (Fernet)
    page = web.get("/m/datasources/").text
    assert f"{PREFIX}neo" in page
    assert "sin probar" in page
    assert SECRET not in page
    assert SECRET not in web.get(f"/m/datasources/{src.id}/edit").text

    # a duplicate name and a bad URI are refused with a message, nothing is stored
    dup = web.post("/m/datasources/", data=_form(token, f"{PREFIX}neo"))
    assert dup.status_code == 422
    assert "Ya existe" in dup.text
    bad = web.post("/m/datasources/", data=_form(token, f"{PREFIX}x", uri="http://x"))
    assert bad.status_code == 422
    badmap = web.post(
        "/m/datasources/", data=_form(token, f"{PREFIX}y", schema_map='{"labels": {"site": "a b"}}')
    )
    assert badmap.status_code == 422
    assert "identificador" in badmap.text
    assert len(run(_sources(settings))) == 1

    # an unreachable source is a result on the page (and its status), never a server error
    res = web.post(f"/m/datasources/{src.id}/test", data={"csrf_token": token})
    assert res.status_code == 200
    assert "Sin respuesta" in res.text
    assert SECRET not in res.text
    assert "sin respuesta" in web.get("/m/datasources/").text
    health = web.get("/api/v1/datasources/health")
    assert health.status_code == 503
    body = health.json()
    assert body["status"] == "degraded"
    assert body["sources"][0]["status"] == "unreachable"
    assert "secret" not in str(body).lower()

    # a changed destination never receives the stored password
    moved = _form(token, f"{PREFIX}neo", secret="", uri="bolt://127.0.0.2:1")
    r = web.post(f"/m/datasources/{src.id}", data=moved)
    assert r.status_code == 422
    assert "vuelva a escribir la contraseña" in r.text
    assert run(_sources(settings))[0].uri == src.uri

    # edit: empty password keeps the stored one; deactivating shows «desactivada»
    before = run(_sources(settings))[0].secret_enc
    r = web.post(
        f"/m/datasources/{src.id}", data=_form(token, f"{PREFIX}neo", secret="", active="")
    )
    assert r.status_code == 303
    after = run(_sources(settings))[0]
    assert after.secret_enc == before
    assert not after.active
    assert "desactivada" in web.get("/m/datasources/").text
    # A7-03: the screen disables the buttons; the server refuses test and sync of an inactive source
    state_before = run(_sources(settings))[0].last_status
    for action in ("test", "sync"):
        res = web.post(f"/m/datasources/{src.id}/{action}", data={"csrf_token": token})
        assert res.status_code == 200
        assert "desactivada" in res.text
    assert run(_sources(settings))[0].last_status == state_before  # nothing was tried

    r = web.post(f"/m/datasources/{src.id}/delete", data={"csrf_token": token})
    assert r.status_code == 303
    assert not run(_sources(settings))
    audit = run(_audit_text(settings))
    assert SECRET not in audit
    assert "has_secret" in audit


def test_only_an_admin_manages_sources_and_a_viewer_reads_the_health(
    web: TestClient, settings: Settings
) -> None:
    viewer = make_user(settings, UserRole.VIEWER, tag="dsvw")
    token = login(web, viewer)
    assert web.get("/m/datasources/").status_code == 403
    assert web.get("/m/datasources/new").status_code == 403
    assert web.post("/m/datasources/", data=_form(token, f"{PREFIX}no")).status_code == 403
    r = web.get("/api/v1/datasources/health")  # viewers may read it
    assert r.status_code in (200, 503)
    assert r.json()["status"] in ("none", "ok", "degraded")  # no sources configured is not an error


def test_a_source_saved_before_the_binding_can_still_be_edited_and_tested(
    web: TestClient, settings: Settings
) -> None:
    from ztnms.core.crypto import SecretBox

    token = login(web, make_user(settings, UserRole.ADMIN))
    legacy_uri = "neo4j://127.0.0.1:1"  # a routing address, no longer accepted for a new source
    box = SecretBox(settings.secret_key)

    async def seed() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = DataSource(
                    type="neo4j", name=f"{PREFIX}viejo", uri=legacy_uri, username="neo4j",
                    secret_enc=box.encrypt("clave-anterior"),
                )  # fmt: skip
                db.add(row)
                await db.commit()
                return row.id
        finally:
            await engine.dispose()

    sid = run(seed())
    page = web.get(f"/m/datasources/{sid}/edit")
    assert "vuelva a escribirla" in page.text  # the form no longer says «sin cambios»
    # testing it is a result on the page, not a server error, and nothing is sent without a password
    res = web.post(f"/m/datasources/{sid}/test", data={"csrf_token": token})
    assert res.status_code == 200
    assert "vuelva a escribirla" in res.text
    # the address is unchanged: it can be renamed and turned off without touching it
    form = _form(token, f"{PREFIX}viejo2", uri=legacy_uri, secret="", active="")
    assert web.post(f"/m/datasources/{sid}", data=form).status_code == 303
    # a new address must be an acceptable one
    bad = _form(token, f"{PREFIX}viejo2", uri="neo4j://127.0.0.1:2", secret=SECRET)
    assert web.post(f"/m/datasources/{sid}", data=bad).status_code == 422
    # retyping the password with a valid address binds it again
    good = _form(token, f"{PREFIX}viejo2", uri=DEAD, secret=SECRET)
    assert web.post(f"/m/datasources/{sid}", data=good).status_code == 303
    assert "(sin cambios)" in web.get(f"/m/datasources/{sid}/edit").text


def test_an_unreadable_password_gives_a_message_in_test_and_sync(
    web: TestClient, settings: Settings
) -> None:
    from ztnms.core.crypto import SecretBox, generate_key

    token = login(web, make_user(settings, UserRole.ADMIN))
    foreign = SecretBox(generate_key()).encrypt("otra-clave")  # written by another installation

    async def seed() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = DataSource(
                    type="neo4j", name=f"{PREFIX}ajena", uri=DEAD, username="neo4j",
                    secret_enc=foreign,
                )  # fmt: skip
                db.add(row)
                await db.commit()
                return row.id
        finally:
            await engine.dispose()

    sid = run(seed())
    for action in ("test", "sync"):
        res = web.post(f"/m/datasources/{sid}/{action}", data={"csrf_token": token})
        assert res.status_code == 200, action
        assert "vuelva a escribirla" in res.text, action
    assert web.get(f"/m/datasources/{sid}/edit").status_code == 200


def test_a_new_password_is_not_saved_for_an_address_that_is_no_longer_accepted(
    web: TestClient, settings: Settings
) -> None:
    from ztnms.core.crypto import SecretBox
    from ztnms.modules.datasources import service

    token = login(web, make_user(settings, UserRole.ADMIN))
    box = SecretBox(settings.secret_key)
    legacy = "neo4j://127.0.0.1:1"

    async def seed() -> int:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                row = DataSource(
                    type="neo4j", name=f"{PREFIX}ligada", uri=legacy, username="neo4j",
                    secret_enc=service._seal(box, legacy, "clave"),
                )  # fmt: skip
                db.add(row)
                await db.commit()
                return row.id
        finally:
            await engine.dispose()

    sid = run(seed())
    # bound to its address, but the address no longer works: the form must not say «sin cambios»
    assert "(sin cambios)" not in web.get(f"/m/datasources/{sid}/edit").text
    form = _form(token, f"{PREFIX}ligada", uri=legacy, secret="nueva")
    assert web.post(f"/m/datasources/{sid}", data=form).status_code == 422


def test_a_stale_form_cannot_restore_an_address_that_was_already_replaced(
    settings: Settings,
) -> None:
    from ztnms.core.crypto import SecretBox
    from ztnms.modules.datasources import service

    box = SecretBox(settings.secret_key)
    legacy = "neo4j://127.0.0.1:1"

    def data(uri: str, secret: str | None) -> service.SourceInput:
        return service.SourceInput(
            type="neo4j", name=f"{PREFIX}carrera", uri=uri, username="neo4j", secret=secret,
            schema_text="", cache_ttl_s=300, sync_interval_s=3600, active=True,
        )  # fmt: skip

    async def go() -> str:
        engine = create_engine(settings, pool_size=2)
        try:
            factory = create_session_factory(engine)
            async with factory() as db:
                row = DataSource(type="neo4j", name=f"{PREFIX}carrera", uri=legacy)
                db.add(row)
                await db.commit()
                sid = row.id
            async with factory() as first, factory() as second:
                stale = await first.get(DataSource, sid)  # the form was opened on the old address
                assert stale is not None
                fresh = await second.get(DataSource, sid)
                assert fresh is not None
                await service.save(second, box, data(DEAD, "clave"), source=fresh)
                await second.commit()  # somebody replaced the address meanwhile
                with pytest.raises(service.SourceFormError):
                    await service.save(first, box, data(legacy, None), source=stale)
                await first.rollback()
            async with factory() as db:
                final = await db.get(DataSource, sid)
                assert final is not None
                return final.uri
        finally:
            await engine.dispose()

    cleanup(settings)
    try:
        assert run(go()) == DEAD
    finally:
        cleanup(settings)


def test_saving_a_source_somebody_deleted_goes_back_to_the_list_with_a_notice(
    web: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ztnms.modules.datasources import service

    token = login(web, make_user(settings, UserRole.ADMIN))
    web.post("/m/datasources/", data=_form(token, f"{PREFIX}borrada"))
    src = run(_sources(settings))[0]

    async def gone(*_a: object, **_k: object) -> None:
        raise service.SourceGoneError("La fuente ya no existe: otra persona la borró.")

    monkeypatch.setattr(service, "save", gone)
    res = web.post(f"/m/datasources/{src.id}", data=_form(token, f"{PREFIX}borrada"))
    assert res.status_code == 303
    assert res.headers["location"].endswith("?gone=1")
    assert "otra persona la borró" in web.get("/m/datasources/?gone=1").text
