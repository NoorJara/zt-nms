"""Cache boundaries: effective credentials, idle lifetime and exclusive leasing."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from ztnms.core.inventory import SnmpVersion, profile_from_fields
from ztnms.modules.poller import snmp_cache


class Client:
    def __init__(self, *args, timing=None, **kwargs):  # type: ignore[no-untyped-def]
        self.closed = False
        self.reusable = True
        self.timing = timing

    def close(self) -> None:
        self.closed = True

    async def __aenter__(self):  # type: ignore[no-untyped-def]
        return self

    async def __aexit__(self, *error) -> None:  # type: ignore[no-untyped-def]
        self.close()


async def test_cache_rotates_credentials_expires_and_does_not_share_active_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(snmp_cache, "SnmpClient", Client)
    now = 10.0
    monkeypatch.setattr(snmp_cache, "time", SimpleNamespace(monotonic=lambda: now))
    p = replace(profile_from_fields(name="lab", version=SnmpVersion.V2C, community="old"), id=8)
    host = "192.0.2.2"
    cache = snmp_cache.SnmpCache(1, idle_s=30)
    async with (
        cache.lease(host, p, 3, 1, None) as original,
        cache.lease(host, p, 3, 1, None) as concurrent,
    ):
        assert concurrent is not original
    async with cache.lease(host, p, 3, 1, None) as same:
        assert same is original
    async with cache.lease(host, replace(p, community="new"), 3, 1, None) as rotated:
        assert rotated is not original
        assert original.closed
    assert cache.metrics()["rotated"] == 1
    now += 31
    cache.expire()
    assert rotated.closed
    assert cache.metrics()["idle"] == 0
    async with cache.lease(host, p, 3, 1, None) as failed:
        failed.reusable = False
    assert failed.closed
    assert cache.metrics()["failed"] == 1
    async with cache.lease(host, p, 3, 1, None) as revoked:
        cache.invalidate(host)
    assert revoked.closed
    assert cache.metrics()["idle"] == 0


async def test_cache_limit_and_v3_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snmp_cache, "SnmpClient", Client)
    p = replace(profile_from_fields(name="lab", version=SnmpVersion.V2C, community="lab"), id=9)
    cache = snmp_cache.SnmpCache(1, idle_s=30)
    async with cache.lease("192.0.2.10", p, 3, 1, None) as first:
        pass
    async with cache.lease("192.0.2.11", p, 3, 1, None) as second:
        pass
    assert first.closed
    v3 = replace(p, version=SnmpVersion.V3)
    async with cache.lease("192.0.2.11", v3, 3, 1, None) as uncached:
        assert second.closed
    assert uncached.closed
    assert cache.metrics()["evicted"] == 1
    assert cache.metrics()["idle"] == 0


async def test_idle_cache_boundary_with_a_thousand_destinations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(snmp_cache, "SnmpClient", Client)
    p = replace(profile_from_fields(name="lab", version=SnmpVersion.V2C, community="lab"), id=9)
    cache = snmp_cache.SnmpCache(64, idle_s=30)
    clients = []
    for i in range(1000):
        host = f"198.18.{i // 250}.{1 + i % 250}"
        async with cache.lease(host, p, 3, 1, None) as client:
            clients.append(client)
        assert cache.metrics()["idle"] <= 64
    assert cache.metrics()["evicted"] == 936
    assert all(client.closed for client in clients[:-64])
    assert not any(client.closed for client in clients[-64:])
    cache.close()
    assert all(client.closed for client in clients)
