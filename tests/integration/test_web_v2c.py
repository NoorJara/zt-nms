"""A node can use a saved SNMP v2c community created from its credential picker."""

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


def test_add_node_with_a_profile_created_in_the_credential_dialog(settings: Settings) -> None:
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
            assert 'data-new-credential="/inventory/credentials/new"' in form.text
            dialog = client.get("/inventory/credentials/new")
            assert dialog.status_code == 200
            assert 'name="community"' in dialog.text
            credential = client.post(
                "/inventory/credentials?dialog=1",
                data={
                    "name": "v2c-172.31.10.251",
                    "version": "v2c",
                    "community": "zt-real-community",
                    "csrf_token": csrf,
                },
            )
            assert credential.status_code == 201
            selected_id = credential.json()["id"]
            site_id = str(run(_site_id(settings)))
            r = client.post(
                "/m/discovery/nodes/new",
                data={
                    "mgmt_ip": "172.31.10.251",
                    "pop": nemo_of(site_id),
                    "role": "PE",
                    "snmp_credential_id": selected_id,
                    "csrf_token": csrf,
                },
            )
            assert r.status_code == 303, r.text
            # Creating a second profile with the same name gives a validation error.
            dup = client.post(
                "/inventory/credentials?dialog=1",
                data={"name": "v2c-172.31.10.251", "community": "x", "csrf_token": csrf},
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
        assert cred_id == selected_id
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


def test_the_trap_mark_is_set_kept_and_removed_from_the_profile_form(settings: Settings) -> None:
    admin = make_user(settings, UserRole.ADMIN, tag="v2ctrap")
    name = "v2c-172.31.10.252-trap"
    run(_pre_clean(settings))

    async def stored() -> tuple[int, bool, str | None, str]:
        engine = create_engine(settings, pool_size=1)
        try:
            async with create_session_factory(engine)() as db:
                cred = (
                    await db.execute(select(SnmpCredential).where(SnmpCredential.name == name))
                ).scalar_one()
                prof = inv.decrypt_profile(SecretBox(settings.secret_key), cred)
                return cred.id, cred.use_for_traps, prof.community, cred.version
        finally:
            await engine.dispose()

    try:
        with client_for(settings, MODULES) as client:
            csrf = login(client, admin)
            data = {"name": name, "version": "v2c", "community": "zt-trap-form", "csrf_token": csrf}
            r = client.post("/inventory/credentials", data={**data, "use_for_traps": "1"})
            assert r.status_code == 303, r.text
            cred_id, marked, community, _ = run(stored())
            assert marked
            assert community == "zt-trap-form"
            page = client.get(f"/inventory/credentials/{cred_id}").text
            assert 'name="use_for_traps" value="1" checked' in page
            assert "para traps</span>" in page
            # editing resends the checked box: the mark and the stored community survive
            edit = {**data, "id": str(cred_id), "community": ""}
            r = client.post("/inventory/credentials", data={**edit, "use_for_traps": "1"})
            assert r.status_code == 303
            assert run(stored())[1:3] == (True, "zt-trap-form")
            r = client.post("/inventory/credentials", data=edit)
            assert r.status_code == 303
            assert run(stored())[1:3] == (False, "zt-trap-form")
            page = client.get(f"/inventory/credentials/{cred_id}").text
            assert 'name="use_for_traps" value="1" checked' not in page
            assert f'{name} <span class="badge-ok">para traps' not in page
            # a v3 profile cannot carry the mark: the receiver only takes v2c
            v3 = {
                **edit,
                "version": "v3",
                "username": "trap-user",
                "security_level": "noAuthNoPriv",
                "use_for_traps": "1",
            }
            r = client.post("/inventory/credentials", data=v3)
            assert r.status_code == 400
            assert "solo sirve en perfiles v2c" in r.text
            assert run(stored())[1:] == (False, "zt-trap-form", "v2c")
    finally:
        run(_pre_clean(settings))
        cleanup(settings)
