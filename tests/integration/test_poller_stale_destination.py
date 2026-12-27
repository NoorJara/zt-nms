"""A4-03: a reading taken under an old address or credential must not become the node's data.

The job carries the address and profile it was planned with. If the node is edited while the job
waits or runs, what came back belongs to the old configuration: no samples, no state."""

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration import test_poller as tp
from tests.integration.test_poller import CPU, UPTIME, FakeDevice, _node, _poll, _samples
from ztnms.core.config import Settings
from ztnms.core.models import Node
from ztnms.modules.poller import runner
from ztnms.modules.poller.worker import Poller

fac = tp.fac  # the same disposable fixture as the poller tests


class EditsTheNodeWhileReading(FakeDevice):
    """The operator changes the node's address in the middle of the read."""

    def __init__(self, fac: async_sessionmaker[AsyncSession], node_id: int, new_ip: str) -> None:
        super().__init__()
        self.fac, self.node_id, self.new_ip = fac, node_id, new_ip

    async def __call__(self, job: runner.NodeJob) -> runner.Reading:
        reading = await super().__call__(job)
        async with self.fac() as db:
            node = await db.get(Node, self.node_id)
            assert node is not None
            node.mgmt_ip = self.new_ip
            await db.commit()
        return reading


async def test_a_reading_of_the_old_address_is_not_stored_for_the_edited_node(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        node, ids = await _node(db, "172.31.10.241", [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
        node_id = node.id
    dev = EditsTheNodeWhileReading(fac, node_id, "172.31.10.242")
    dev.values["172.31.10.241"] = {UPTIME: 600_000, CPU: 77}
    await _poll(Poller(fac, settings, reader=dev), fac)
    assert dev.calls == 1
    assert await _samples(fac, ids["cpu.usage"]) == [], "a sample of the old address was stored"
    async with fac() as db:
        found = (await db.execute(select(Node).where(Node.id == node_id))).scalar_one()
        assert found.mon_last_ok_at is None
        left = (
            await db.execute(
                text("SELECT count(*) FROM sample_status WHERE item_id = :i"),
                {"i": ids["cpu.usage"]},
            )
        ).scalar_one()
        assert left == 0


async def test_an_unchanged_node_keeps_storing_its_readings(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    async with fac() as db:
        _, ids = await _node(db, "172.31.10.243", [("cpu.usage", CPU, "gauge", {})])
        await db.commit()
    dev = FakeDevice()
    dev.values["172.31.10.243"] = {UPTIME: 600_000, CPU: 12}
    await _poll(Poller(fac, settings, reader=dev), fac)
    assert await _samples(fac, ids["cpu.usage"]) == [12.0]
