"""The shipped IETF set loads into the database once (post_migrate), and modules imported by the
installation are never replaced by the shipped ones."""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core.db import create_session_factory
from ztnms.core.models import AppSetting
from ztnms.modules.mibdb.models import MibModule, MibNotification, MibObject
from ztnms.modules.mibdb.store import (
    GENERATION_KEY,
    ORIGIN_BUILTIN,
    ORIGIN_IMPORTED,
    builtin_names,
    builtin_sources_dir,
    load_builtin,
)


async def _count(factory, model) -> int:  # type: ignore[no-untyped-def]
    async with factory() as db:
        return int((await db.execute(select(func.count()).select_from(model))).scalar_one())


async def test_builtin_set_loads_once_and_respects_imported(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    await load_builtin(factory, None, force=True)
    names = set(builtin_names(builtin_sources_dir()))
    async with factory() as db:
        loaded = set(
            (
                await db.execute(select(MibModule.name).where(MibModule.origin == ORIGIN_BUILTIN))
            ).scalars()
        )
        gen = (await db.get(AppSetting, GENERATION_KEY)).value  # type: ignore[union-attr]
        if_oper = (
            await db.execute(
                select(MibObject)
                .join(MibModule, MibModule.id == MibObject.module_id)
                .where(MibObject.name == "ifOperStatus", MibModule.name == "IF-MIB")
            )
        ).scalar_one()
    assert names <= loaded | {"ETHERLIKE-MIB"}
    assert await _count(factory, MibObject) > 3000
    assert await _count(factory, MibNotification) > 20
    assert if_oper.oid == "1.3.6.1.2.1.2.2.1.8"
    assert if_oper.enum_values == {
        "up": 1, "down": 2, "testing": 3, "unknown": 4, "dormant": 5, "notPresent": 6,
        "lowerLayerDown": 7,
    }  # fmt: skip

    # unchanged snapshot: nothing is reloaded
    assert await load_builtin(factory, None) == 0

    # a module "imported" by the installation is kept when the shipped set is reloaded
    async with factory() as db:
        await db.execute(
            update(MibModule).where(MibModule.name == "BGP4-MIB").values(origin=ORIGIN_IMPORTED)
        )
        await db.commit()
    await load_builtin(factory, None, force=True)
    async with factory() as db:
        bgp = (await db.execute(select(MibModule).where(MibModule.name == "BGP4-MIB"))).scalar_one()
        assert bgp.origin == ORIGIN_IMPORTED
        gen2 = (await db.get(AppSetting, GENERATION_KEY)).value  # type: ignore[union-attr]
        await db.execute(
            update(MibModule).where(MibModule.name == "BGP4-MIB").values(origin=ORIGIN_BUILTIN)
        )
        await db.commit()
    assert gen2 > gen
