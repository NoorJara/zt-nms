"""The real network uses SNMP v2c only: adding a node needs just the community string."""

from sqlalchemy import select, text

from tests.integration.webtools import (
    PREFIX,
    cleanup,
    client_for,
    csrf_from,
    login,
    make_user,
    mnemo,
    nemo_of,
    run,
)
from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site, SnmpCredential
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole

MODULES = load_modules(["about", "snmp", "discovery"])


async def _pre_clean(settings: Settings) -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(
                text("DELETE FROM node WHERE mgmt_ip IN ('172.31.10.251', '172.31.10.252')")
            )
            await db.execute(
                text("DELETE FROM snmp_credential WHERE name LIKE 'v2c-172.31.10.25%'")
            )
            await db.commit()
    finally:
        await engine.dispose()


async def _site_id(settings: Settings) -> int:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            return (
                await db.execute(select(Site.id).where(Site.name == f"{PREFIX}v2csite"))
            ).scalar_one()
    finally:
        await engine.dispose()


def test_add_node_with_only_a_community_creates_a_reusable_v2c_profile(settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN, tag="v2c")
    run(_pre_clean(settings))
    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, admin)
            site = client.post(
                "/inventory/pops",
                data={
                    "name": f"{PREFIX}v2csite",
                    "nemonico": mnemo(f"{PREFIX}v2csite"),
                    "csrf_token": csrf_from(client.get("/inventory/pops").text),
                },
            )
            assert site.status_code == 303
            form = client.get("/m/discovery/nodes/new")
            assert form.status_code == 200
            assert "Community SNMP v2c" in form.text
            site_id = str(run(_site_id(settings)))
            r = client.post(
                "/m/discovery/nodes/new",
                data={
                    "mgmt_ip": "172.31.10.251",
                    "pop": nemo_of(site_id),
                    "role": "PE",
                    "community": "zt-real-community",
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 303, r.text
            # a second node with the same profile name is a clean error, not a crash
            dup = client.post(
                "/m/discovery/nodes/new",
                data={
                    "mgmt_ip": "172.31.10.252",
                    "pop": nemo_of(site_id),
                    "role": "PE",
                    "community": "x",
                    "community_name": "v2c-172.31.10.251",
                    "csrf_token": csrf,
                },
            )
            assert dup.status_code == 400
            assert "zt-real-community" not in dup.text
            creds = client.get("/inventory/credentials")
            assert "v2c-172.31.10.251" in creds.text
            assert "zt-real-community" not in creds.text  # never shown
            assert 'class="v3-fold"' in creds.text  # v3 exists but is folded away

        async def check() -> tuple[str, int | None]:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    node = (
                        await db.execute(select(Node).where(Node.mgmt_ip == "172.31.10.251"))
                    ).scalar_one()
                    cred = await db.get(SnmpCredential, node.snmp_credential_id)
                    assert cred is not None
                    prof = inv.decrypt_profile(SecretBox(settings.secret_key), cred)
                    assert cred.version == "v2c"
                    return prof.community or "", node.snmp_credential_id
            finally:
                await engine.dispose()

        community, cred_id = run(check())
        assert community == "zt-real-community"
        assert cred_id is not None
    finally:
        cleanup(settings)

        async def drop() -> None:
            engine = create_engine(settings, pool_size=1)
            try:
                async with create_session_factory(engine)() as db:
                    await db.execute(
                        text("DELETE FROM snmp_credential WHERE name LIKE 'v2c-172.31.10.25%'")
                    )
                    await db.commit()
            finally:
                await engine.dispose()

        run(drop())
