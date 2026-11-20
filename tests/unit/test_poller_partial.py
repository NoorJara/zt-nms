"""#7 of the audit: a request that fails after another one answered keeps the valid samples; the
node's reachability is kept apart from the error of each affected item."""

import time
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from ztnms.modules.poller import runner
from ztnms.modules.poller.runner import Baselines, NodeJob, PollItem, interpret, snmp_reader
from ztnms.modules.snmp.client import ErrorKind, SnmpError


def _job(n: int = 25) -> NodeJob:
    items = [
        PollItem(i, 100 + i, f"1.3.6.1.4.1.99.{i}.0", "gauge", "cpu.usage", {})
        for i in range(1, n + 1)
    ]
    return NodeJob(1, "198.18.0.1", object(), items, timeout_s=1, retries=0)


class FakeClient:
    """Answers the requests in order: a value dict, or an exception to raise."""

    script: ClassVar[list[Any]] = []

    def __init__(self, *_a: Any, **_k: Any) -> None:
        self.calls = 0

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *_a: Any) -> None:
        return None

    async def get(self, oids: list[str]) -> dict[str, Any]:
        step = FakeClient.script[self.calls]
        self.calls += 1
        if isinstance(step, Exception):
            raise step
        return {oid: step.get(oid, 5) for oid in oids}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeClient]:
    monkeypatch.setattr(runner, "SnmpClient", FakeClient)
    return FakeClient


async def test_a_later_request_that_times_out_keeps_the_first_samples(
    fake: type[FakeClient],
) -> None:
    fake.script = [{runner.SYS_UPTIME: 123456}, SnmpError(ErrorKind.TIMEOUT, "no answer")]
    job = _job(25)  # sysUpTime + 25 items = two requests of 20 and 6
    reading = await snmp_reader(job)
    assert reading.ok  # the node ANSWERED: this is not «sin respuesta»
    assert reading.error is None
    res = interpret(job, reading, Baselines(), time.time())
    assert res.answered
    assert res.uptime_ticks == 123456
    assert len(res.numeric) == 19  # the items of the first request (20 OIDs - sysUpTime)
    assert res.errors == 6  # only the items of the failed request
    why = {m: w for m, _v, _s, w in res.last if w}
    assert len(why) == 6
    assert all("lectura interrumpida" in w for w in why.values())


async def test_an_error_status_loses_only_that_request(fake: type[FakeClient]) -> None:
    fake.script = [SnmpError(ErrorKind.ERROR_STATUS, "tooBig at 3"), {}]
    job = _job(25)
    reading = await snmp_reader(job)
    assert reading.ok  # the device replied, and the next request was still tried
    res = interpret(job, reading, Baselines(), time.time())
    assert len(res.numeric) == 6
    assert res.errors == 19


async def test_no_request_answered_is_the_node_not_answering(fake: type[FakeClient]) -> None:
    fake.script = [SnmpError(ErrorKind.TIMEOUT, "x")]
    reading = await snmp_reader(_job(5))
    assert not reading.ok
    assert reading.error is not None
    assert "no contestó" in reading.error
    res = interpret(_job(5), reading, Baselines(), time.time())
    assert not res.answered
    assert res.errors == 5


async def test_job_timing_keeps_queue_reader_and_store_separate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter([2.0, 3.0, 4.0, 6.0])
    monkeypatch.setattr(
        runner, "time", SimpleNamespace(monotonic=lambda: next(clock), time=lambda: 100.0)
    )

    async def reader(_job: NodeJob) -> runner.Reading:
        return runner.Reading(False, "timeout")

    async def store(*_args: object) -> tuple[int, int]:
        return 0, 0

    monkeypatch.setattr(runner, "store", store)
    result = await runner.run_job(async_sessionmaker(), _job(1), reader, Baselines(), queued_at=1.0)
    assert (result.queue_ms, result.read_ms, result.process_ms, result.persist_ms) == (
        1000,
        1000,
        1000,
        2000,
    )
    assert result.duration_ms == 2000  # existing duration includes interpretation, before store
