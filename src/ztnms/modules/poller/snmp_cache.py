"""Shard-local idle SNMPv2c clients. Active operations still use the poller's existing limits."""

from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, fields

from ztnms.core.inventory import SnmpProfile, SnmpVersion
from ztnms.modules.snmp.client import SnmpClient, SnmpTiming

Key = tuple[SnmpProfile, float, int, bool]
AUTO_CACHE_MIN = 128
AUTO_CACHE_MAX = 4096


def auto_cache_size(destinations: int) -> int:
    """One idle client per destination of the shard, 25 % and 16 more for growth between checks."""
    return min(AUTO_CACHE_MAX, max(AUTO_CACHE_MIN, -(-destinations * 5 // 4) + 16))


@dataclass(slots=True)
class Idle:
    key: Key
    client: SnmpClient
    expires: float


class SnmpCache:
    def __init__(self, limit: int, idle_s: float) -> None:
        self.limit = limit
        self.idle_s = idle_s
        self.idle: OrderedDict[str, Idle] = OrderedDict()
        self.active: dict[str, Key] = {}
        self.invalidated: set[str] = set()
        self.closed = False
        self.counts = dict.fromkeys(
            ("hits", "misses", "expired", "evicted", "rotated", "failed"), 0
        )

    def expire(self) -> None:
        now = time.monotonic()
        while self.idle and next(iter(self.idle.values())).expires <= now:
            _, entry = self.idle.popitem(last=False)
            entry.client.close()
            self.counts["expired"] += 1

    def invalidate(self, host: str) -> None:
        if (entry := self.idle.pop(host, None)) is not None:
            entry.client.close()
            self.counts["rotated"] += 1
        if host in self.active:
            self.invalidated.add(host)

    def close(self) -> None:
        self.closed = True
        while self.idle:
            self.idle.popitem()[1].client.close()

    def metrics(self) -> dict[str, int | float]:
        return {
            **self.counts,
            "limit": self.limit,
            "idle_s": self.idle_s,
            "idle": len(self.idle),
            "leased": len(self.active),
        }

    @asynccontextmanager
    async def lease(
        self,
        host: str,
        profile: SnmpProfile,
        wait_s: float,
        retries: int,
        timing: SnmpTiming | None,
    ) -> AsyncIterator[SnmpClient]:
        self.expire()
        key = (profile, wait_s, retries, timing is not None)
        entry = self.idle.pop(host, None)
        if entry and entry.key != key:
            entry.client.close()
            self.counts["rotated"] += 1
            entry = None
        if host in self.active and self.active[host] != key:
            self.invalidated.add(host)
        if (
            self.closed
            or not self.limit
            or host in self.active
            or profile.id is None
            or profile.version != SnmpVersion.V2C
        ):
            async with SnmpClient(
                host, profile, timeout=wait_s, retries=retries, timing=timing
            ) as c:
                yield c
            return
        if entry:
            self.counts["hits"] += 1
            client = entry.client
            if timing is not None and client.timing is not None:
                for attr in fields(timing):
                    setattr(client.timing, attr.name, getattr(timing, attr.name))
        else:
            self.counts["misses"] += 1
            client = SnmpClient(host, profile, timeout=wait_s, retries=retries, timing=timing)
        self.active[host] = key
        try:
            yield client
        except BaseException:
            client.close()
            self.counts["failed"] += 1
            raise
        else:
            if not client.reusable or self.closed or host in self.invalidated:
                client.close()
                self.counts["failed"] += int(not client.reusable)
            else:
                if len(self.idle) == self.limit:
                    self.idle.popitem(last=False)[1].client.close()
                    self.counts["evicted"] += 1
                self.idle[host] = Idle(key, client, time.monotonic() + self.idle_s)
        finally:
            self.active.pop(host, None)
            self.invalidated.discard(host)
