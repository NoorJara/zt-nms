"""Helpers for web integration tests (FastAPI TestClient against the dev database)."""

from __future__ import annotations

import asyncio
import re
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from ztnms.core import auth
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    AiBackendConfig,
    AppSetting,
    AppUser,
    DataSource,
    Document,
    LegacyImport,
    MonitoringPolicy,
    Node,
    Policy,
    Site,
    SnmpCredential,
)
from ztnms.core.modules import LoadedModules
from ztnms.core.roles import UserRole
from ztnms.web.app import create_app

PREFIX = "tw_"
PASSWORD = "clave-de-prueba-123"
_CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)" value="([^"]+)"')


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


async def _create_user(
    settings: Settings, username: str, role: UserRole, must_change: bool
) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await auth.create_user(db, username, PASSWORD, role, must_change_password=must_change)
            await db.commit()
    finally:
        await engine.dispose()


async def _cleanup(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Document).where(Document.title.like(f"{PREFIX}%")))
            await db.execute(delete(AiBackendConfig))
            await db.execute(delete(LegacyImport))
            await db.execute(delete(DataSource).where(DataSource.name.like(f"{PREFIX}%")))
            await db.execute(
                delete(MonitoringPolicy).where(MonitoringPolicy.name.like(f"{PREFIX}%"))
            )
            tw_sites = select(Site.id).where(Site.name.like(f"{PREFIX}%"))
            await db.execute(delete(Node).where(Node.site_id.in_(tw_sites)))
            await db.execute(delete(Site).where(Site.name.like(f"{PREFIX}%")))
            tw_creds = select(SnmpCredential.id).where(SnmpCredential.name.like(f"{PREFIX}%"))
            await db.execute(
                delete(AppSetting).where(
                    AppSetting.key == "snmp.default_credential_id",
                    AppSetting.value.in_(select(func.to_jsonb(tw_creds.subquery().c.id))),
                )
            )
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name.like(f"{PREFIX}%")))
            await db.execute(delete(Policy).where(Policy.scope.in_(("global", "role"))))
            await db.execute(delete(AppUser).where(AppUser.username.like(f"{PREFIX}%")))
            await db.commit()
    finally:
        await engine.dispose()


def new_username(tag: str) -> str:
    return f"{PREFIX}{tag}_{secrets.token_hex(3)}"


def make_user(
    settings: Settings, role: UserRole, *, must_change: bool = False, tag: str = ""
) -> str:
    name = new_username(tag or role.value)
    run(_create_user(settings, name, role, must_change))
    return name


def cleanup(settings: Settings) -> None:
    run(_cleanup(settings))


@contextmanager
def client_for(settings: Settings, modules: LoadedModules) -> Iterator[TestClient]:
    app = create_app(settings, modules)
    with TestClient(app, base_url="http://testserver", follow_redirects=False) as client:
        yield client


def csrf_from(html: str) -> str:
    match = _CSRF_RE.search(html)
    assert match, "no CSRF token in page"
    return match.group(1)


def login(client: TestClient, username: str, password: str = PASSWORD) -> str:
    """Log in and return the session CSRF token (from the next page)."""
    page = client.get("/login")
    r = client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "login_csrf": csrf_from(page.text),
            "next": "/",
        },
    )
    assert r.status_code == 303, r.text
    landing = client.get(r.headers["location"])
    assert landing.status_code == 200, landing.text
    return csrf_from(landing.text)


def drain(
    settings: Settings | None = None, modules: tuple[str, ...] = ("snmp", "discovery")
) -> None:
    """Run the onboarding pipeline in-process until nothing is pending (the web only queues it;
    in production the zt-worker container runs it)."""
    from ztnms.core.modules import load_modules
    from ztnms.core.pipeline import Scheduler

    cfg = settings or Settings()

    async def _run() -> None:
        engine = create_engine(cfg, pool_size=5)
        try:
            sched = Scheduler(
                create_session_factory(engine), cfg, load_modules(modules).pipeline_stages
            )
            await asyncio.wait_for(sched.drain(), timeout=300)
        finally:
            await engine.dispose()

    run(_run())


def mnemo(name: str) -> str:
    """A stable, valid POP mnemonic for a test POP made from its name (new POPs need one)."""
    import zlib

    return "TW" + format(zlib.crc32(name.encode()), "08X")[:6]


def nemo_of(site_id: int | str) -> str:
    """The mnemonic of a POP made by a test (the node form takes the POP by mnemonic)."""

    async def _get() -> str:
        engine = create_engine(Settings(), pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                from ztnms.core.models import Site

                site = await db.get(Site, int(site_id))
                assert site is not None
                assert site.nemonico, "the test POP has no mnemonic"
                return str(site.nemonico)
        finally:
            await engine.dispose()

    return run(_get())


async def author_id(db: Any) -> int:
    """An active operator, as whoever confirms an import: a job without an author does nothing."""
    user = await auth.create_user(
        db, new_username("author"), PASSWORD, UserRole.OPERATOR, must_change_password=False
    )
    return int(user.id)
