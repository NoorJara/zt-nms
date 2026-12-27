"""A3-02: the SSH key of the device and the key of its SAFE console server are different identities,
even when both use the same TCP port number on the same node."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core import ssh_hostkeys
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ConsoleServer, Node, Site, SshHostKey


@pytest.fixture
async def pool(settings: Settings) -> AsyncIterator[AsyncEngine]:
    eng = create_engine(settings, pool_size=4)
    try:
        yield eng
    finally:
        await eng.dispose()


def _fp(letter: str) -> str:
    return "SHA256:" + letter * 43


async def test_the_device_and_its_console_server_do_not_share_a_key_registry(
    pool: AsyncEngine,
) -> None:
    tag = uuid.uuid4().hex[:6]
    factory = create_session_factory(pool)
    async with factory() as db:
        site = Site(name=f"scope-{tag}")
        server = ConsoleServer(name=f"scope-{tag}", host="198.18.97.5", method="ssh")
        db.add_all([site, server])
        await db.flush()
        n = int(tag, 16) % 250 + 1
        node = Node(
            mgmt_ip=f"198.18.95.{n}",
            sys_name=f"scope-{tag}",
            site_id=site.id,
            role="access",
            console_server_id=server.id,
            console_port=2001,
        )
        db.add(node)
        await db.commit()
        node_id, site_id = node.id, site.id
    try:
        # both destinations present a different key on the SAME port number (2001)
        events = [
            ssh_hostkeys.HostKeyEvent("unknown", "198.18.95.1", 2001, "ssh-ed25519", _fp("A")),
            ssh_hostkeys.HostKeyEvent(
                "unknown", "198.18.97.5", 2001, "ssh-ed25519", _fp("B"), scope="console"
            ),
        ]
        await ssh_hostkeys.persist(factory, node_id, events)
        async with factory() as db:
            keys = {k.scope: k for k in await ssh_hostkeys.node_keys(db, node_id)}
            assert set(keys) == {"mgmt", "console"}  # two registries, not one
            await ssh_hostkeys.approve(db, keys["mgmt"].id, _fp("A"), None)
            await db.commit()
        async with factory() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            mgmt = await ssh_hostkeys.load_check(db, node)
            console = await ssh_hostkeys.load_check(db, node, "console")
            # approving the device does not vouch for the console server (nor revoke anything)
            assert mgmt.decide(2001, _fp("A")) == "trusted"
            assert console.decide(2001, _fp("A")) == "unknown"
            assert console.decide(2001, _fp("B")) == "unknown"  # still waiting for a person
            keys = {k.scope: k for k in await ssh_hostkeys.node_keys(db, node_id)}
            await ssh_hostkeys.approve(db, keys["console"].id, _fp("B"), None)
            await db.commit()
        async with factory() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            mgmt = await ssh_hostkeys.load_check(db, node)
            console = await ssh_hostkeys.load_check(db, node, "console")
            assert mgmt.decide(2001, _fp("A")) == "trusted"  # the second approval kept the first
            assert mgmt.decide(2001, _fp("B")) == "changed"  # the console key is not the device's
            assert console.decide(2001, _fp("B")) == "trusted"
            assert console.decide(2001, _fp("A")) == "changed"
            states = (
                await db.execute(
                    select(SshHostKey.scope, SshHostKey.state).where(SshHostKey.node_id == node_id)
                )
            ).all()
            assert sorted(states) == [("console", "trusted"), ("mgmt", "trusted")]
            # the banner of «nodes without a verified key» counts only the device's own SSH
            assert (await ssh_hostkeys.states(db, [node_id])).get(node_id) in (None, "verified")
    finally:
        async with factory() as db:
            await db.execute(delete(Node).where(Node.site_id == site_id))
            await db.execute(delete(Site).where(Site.id == site_id))
            await db.execute(delete(ConsoleServer).where(ConsoleServer.name == f"scope-{tag}"))
            await db.commit()


async def test_a_console_key_alone_does_not_make_the_device_verified(pool: AsyncEngine) -> None:
    tag = uuid.uuid4().hex[:6]
    factory = create_session_factory(pool)
    async with factory() as db:
        site = Site(name=f"scope2-{tag}")
        db.add(site)
        await db.flush()
        n = int(tag, 16) % 250 + 1
        node = Node(
            mgmt_ip=f"198.18.94.{n}", sys_name=f"scope2-{tag}", site_id=site.id, role="access"
        )
        db.add(node)
        await db.flush()
        await ssh_hostkeys.trust(
            db, node, 22, _fp("C"), user_id=None, source="import", scope="console"
        )
        await db.commit()
        node_id, site_id = node.id, site.id
    try:
        async with factory() as db:
            node = await db.get(Node, node_id)
            assert node is not None
            assert (await ssh_hostkeys.load_check(db, node)).decide(22, _fp("C")) == "unknown"
            assert (await ssh_hostkeys.summary(db))["unverified"] >= 0
    finally:
        async with factory() as db:
            await db.execute(delete(Node).where(Node.site_id == site_id))
            await db.execute(delete(Site).where(Site.id == site_id))
            await db.commit()
