"""A2-06: activating picked OID instances commits in chunks; each chunk commits together with the
probe's record of what it created, so an interruption never leaves active monitoring unlisted."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core import inventory as inv
from ztnms.core.db import create_session_factory
from ztnms.core.models import CatalogItem, Node, OidProbe, OidProbeResult, Site
from ztnms.modules.discovery import oid_probe

SITE = "tp-oidchunk"
BASE = "1.3.6.1.2.1.2.2.1.10"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await db.execute(delete(OidProbe).where(OidProbe.name == "tp-oidchunk"))
            sites = select(Site.id).where(Site.name == SITE)
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.name == SITE))
            await db.commit()

    await clean()
    yield f
    await clean()


async def test_an_interruption_between_chunks_keeps_the_record_of_the_first(
    fac: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with fac() as db:
        site = await inv.save_site(db, site=None, name=SITE)
        probe = OidProbe(
            name="tp-oidchunk", oid=BASE, value_type="counter", unit="B", interval_s=60,
            status="done", finished_at=datetime.now(UTC),
        )  # fmt: skip
        db.add(probe)
        await db.flush()
        selection: dict[int, list[str]] = {}
        for n in (1, 2, 3):
            node = await inv.create_node(
                db,
                mgmt_ip=f"198.18.212.{n}",
                site_id=site.id,
                role=inv.NodeRole.ACCESS,
                snmp_credential_id=None,
            )
            instances = [{"oid": f"{BASE}.{i}", "index": str(i), "name": f"if{i}"} for i in (1, 2)]
            db.add(
                OidProbeResult(
                    probe_id=probe.id,
                    node_id=node.id,
                    status="valid",
                    is_table=True,
                    instances=instances,
                )
            )
            selection[node.id] = [i["oid"] for i in instances]
        await db.commit()
        probe_id = probe.id
    async with fac() as other:
        saved = await other.get(OidProbe, probe_id)
        assert saved is not None
        token = oid_probe.token_of(saved, selection)

    monkeypatch.setattr(oid_probe, "APPLY_CHUNK", 2)
    real_existing = oid_probe._existing
    calls = {"n": 0}

    async def breaks_in_the_second_chunk(*a, **k):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 3:  # the first item of the second chunk
            raise RuntimeError("the worker was interrupted")
        return await real_existing(*a, **k)

    monkeypatch.setattr(oid_probe, "_existing", breaks_in_the_second_chunk)
    with pytest.raises(RuntimeError):
        await oid_probe.apply(fac, probe_id, selection, token, user_id=None)

    async with fac() as db:
        created = list(
            (
                await db.execute(
                    select(CatalogItem.id).where(CatalogItem.attrs["probe"].astext == str(probe_id))
                )
            ).scalars()
        )
        probe = await db.get(OidProbe, probe_id)
        assert probe is not None
        listed = list((probe.applied or {}).get("new_ids", []))
    assert len(created) == 2, "the first chunk should be committed"
    assert sorted(listed) == sorted(created), "created items are not listed in the probe's record"

    # the retry continues from there and ends with everything listed once
    monkeypatch.setattr(oid_probe, "_existing", real_existing)
    done = await oid_probe.apply(fac, probe_id, selection, token, user_id=None)
    assert done["created"] == 4
    async with fac() as db:
        probe = await db.get(OidProbe, probe_id)
        assert probe is not None
        assert len(probe.applied["new_ids"]) == 6
