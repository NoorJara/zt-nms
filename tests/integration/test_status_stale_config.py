"""A2-03: the periodic check must never send a node's old credential to its new address.

The check chooses a profile, then reads the node again to get its address.
If an operator changes the address and the credential in between, the old community must not reach
the new destination, and the answer must not be attributed to the changed configuration."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.inventory import SnmpProfile
from ztnms.core.models import Node, Site
from ztnms.modules.discovery import status
from ztnms.modules.discovery.status import check_all

OLD_IP, NEW_IP = "198.18.77.8", "198.18.77.9"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            sites = select(Site.id).where(Site.name.like("tsc-%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name.like("tsc-%")))
            await db.execute(text("DELETE FROM snmp_credential WHERE name LIKE 'tsc-%'"))
            await db.commit()

    await clean()
    yield f
    await clean()


async def test_old_credential_is_never_sent_to_the_new_address(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = SecretBox(settings.secret_key)
    async with fac() as db:
        site = await inv.save_site(db, site=None, name="tsc-site")
        old = await inv.save_credential(
            db, box, credential=None, name="tsc-old", version=inv.SnmpVersion.V2C,
            community="old-community",
        )  # fmt: skip
        new = await inv.save_credential(
            db, box, credential=None, name="tsc-new", version=inv.SnmpVersion.V2C,
            community="new-community",
        )  # fmt: skip
        node = await inv.create_node(
            db, mgmt_ip=OLD_IP, site_id=site.id, role=inv.NodeRole.PE, snmp_credential_id=old.id
        )  # fmt: skip
        await db.commit()
        node_id, new_cred_id = node.id, new.id

    real_effective = inv.effective_profile
    changed = False

    async def effective_then_change(db, box_, **kw):  # type: ignore[no-untyped-def]
        """The operator edits the node right after the check chose its profile."""
        nonlocal changed
        eff = await real_effective(db, box_, **kw)
        if kw.get("node_cred_id") is not None and not changed:
            changed = True
            async with fac() as other:
                n = await other.get(Node, node_id)
                assert n is not None
                n.mgmt_ip = NEW_IP
                n.snmp_credential_id = new_cred_id
                await other.commit()
        return eff

    sent: list[tuple[str, str]] = []

    async def fake_ticks(node: Node, profile: SnmpProfile, wait_s: float) -> int | None:
        sent.append((str(node.mgmt_ip), profile.community or ""))
        return 123

    monkeypatch.setattr(status.inv, "effective_profile", effective_then_change)
    monkeypatch.setattr(status, "_get_ticks", fake_ticks)

    await check_all(fac, settings)

    assert changed, "the test did not change the node in between"
    assert (NEW_IP, "old-community") not in sent, (
        f"the old community reached the new address: {sent}"
    )
    assert (OLD_IP, "new-community") not in sent
    async with fac() as db:
        found = await db.get(Node, node_id)
        assert found is not None
        # an answer taken under the old configuration is not recorded for the changed node
        assert found.mon_last_ok_at is None
