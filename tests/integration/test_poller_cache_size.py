"""The SNMP client cache follows the shard's destinations (E1000: a fixed 128 cost 3.7x CPU).

A cache smaller than the destinations is evicted in a cycle and every read rebuilds its engine, so
unless the operator sets a size the poller counts the shard destinations and keeps room."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration import test_poller as tp
from tests.integration.test_poller import CPU, _node
from ztnms.core.config import Settings
from ztnms.modules.poller import runner
from ztnms.modules.poller.snmp_cache import AUTO_CACHE_MAX, AUTO_CACHE_MIN, auto_cache_size
from ztnms.modules.poller.worker import Poller

fac = tp.fac


def test_the_automatic_size_has_a_floor_a_margin_and_a_ceiling() -> None:
    assert auto_cache_size(0) == AUTO_CACHE_MIN
    assert auto_cache_size(50) == AUTO_CACHE_MIN
    assert auto_cache_size(250) >= 250 * 5 // 4  # the E1000 shard: 250 destinations
    assert auto_cache_size(250) > 250
    assert auto_cache_size(10**6) == AUTO_CACHE_MAX


async def test_the_shard_counts_its_destinations_and_the_cache_grows_to_fit(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        before = await runner.shard_destinations(db, settings)
        for n in range(3):
            await _node(db, f"172.31.10.{200 + n}", [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    async with fac() as db:
        assert await runner.shard_destinations(db, settings) == before + 3
    auto = settings.model_copy(update={"poller_snmp_cache_size": None})
    poller = Poller(fac, auto)
    assert poller.snmp_cache.limit == AUTO_CACHE_MIN
    await poller._size_cache()
    assert poller.snmp_cache.limit == auto_cache_size(before + 3)


async def test_a_size_set_by_the_operator_is_kept(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    fixed = settings.model_copy(update={"poller_snmp_cache_size": 7})
    poller = Poller(fac, fixed)
    await poller._size_cache()
    assert poller.snmp_cache.limit == 7
    off = settings.model_copy(update={"poller_snmp_cache_size": 0})
    assert Poller(fac, off).snmp_cache.limit == 0
