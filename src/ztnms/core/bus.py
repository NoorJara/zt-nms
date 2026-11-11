"""Internal notification bus (ARCHITECTURE section 2): PostgreSQL ``LISTEN/NOTIFY``.

Notifications are *wake-up calls*, not a queue: the state that matters is always in a table
(e.g. ``document.extract_status = 'pending'``) and consumers rescan it when woken up, on reconnect
and every ``interval`` seconds anyway. A notification lost while a worker restarts costs only
latency.

Publishers inside a web request use :func:`notify` on their SQLAlchemy session: PostgreSQL delivers
the notification only if the transaction commits. Workers use :class:`PgBus`.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from typing import Any, Protocol

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ztnms.core.config import Settings
from ztnms.core.logging import get_logger

log = get_logger("ztnms.bus")

_CHANNEL_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
MAX_PAYLOAD = 7999  # PostgreSQL NOTIFY limit is 8000 bytes
WAKEUP_TIMER = "timer"
WAKEUP_RECONNECT = "reconnect"


class BusError(Exception):
    pass


def check_channel(channel: str) -> str:
    if not _CHANNEL_RE.match(channel):
        raise BusError(f"invalid channel name: {channel!r}")
    return channel


def check_payload(payload: str) -> str:
    if len(payload.encode("utf-8")) > MAX_PAYLOAD:
        raise BusError("payload too large for NOTIFY")
    return payload


class Bus(Protocol):
    async def publish(self, channel: str, payload: str = "") -> None:
        """Send a short notification (payload < 8000 bytes)."""
        ...

    def wakeups(self, channel: str, *, interval: float) -> AsyncIterator[str]:
        """Yield a payload on each notification, ``"timer"`` every ``interval`` s without one and
        ``"reconnect"`` after the listening connection was re-established."""
        ...


async def notify(db: AsyncSession, channel: str, payload: str = "") -> None:
    """Transactional notification: delivered when ``db`` commits, dropped on rollback."""
    await db.execute(
        text("SELECT pg_notify(:c, :p)"),
        {"c": check_channel(channel), "p": check_payload(payload)},
    )


def connect_kwargs(settings: Settings) -> dict[str, Any]:
    return {
        "host": settings.db_host,
        "port": settings.db_port,
        "user": settings.db_user,
        "password": settings.db_password.get_secret_value(),
        "database": settings.db_name,
        "server_settings": {"application_name": f"zt-nms-{settings.role}-bus"},
    }


class PgBus:
    """``LISTEN/NOTIFY`` on dedicated asyncpg connections (one per subscription), reconnecting."""

    def __init__(self, settings: Settings, *, retry_s: float = 2.0) -> None:
        self._kwargs = connect_kwargs(settings)
        self._retry_s = retry_s
        self._pub: asyncpg.Connection | None = None
        self._pub_lock = asyncio.Lock()

    async def publish(self, channel: str, payload: str = "") -> None:
        check_channel(channel)
        check_payload(payload)
        async with self._pub_lock:
            for attempt in (1, 2):
                try:
                    if self._pub is None or self._pub.is_closed():
                        self._pub = await asyncpg.connect(**self._kwargs)
                    await self._pub.execute("SELECT pg_notify($1, $2)", channel, payload)
                    return
                except (OSError, asyncpg.PostgresConnectionError, asyncpg.InterfaceError):
                    self._pub = None
                    if attempt == 2:
                        raise

    async def wakeups(self, channel: str, *, interval: float) -> AsyncIterator[str]:
        check_channel(channel)
        queue: asyncio.Queue[str] = asyncio.Queue()
        lost = asyncio.Event()

        def on_notify(_conn: object, _pid: int, _channel: str, payload: str) -> None:
            queue.put_nowait(payload)

        def on_terminate(_conn: object) -> None:
            lost.set()

        first = True
        while True:
            try:
                conn = await asyncpg.connect(**self._kwargs)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
                log.warning("bus_connect_failed", channel=channel, error=type(exc).__name__)
                await asyncio.sleep(self._retry_s)
                continue
            lost.clear()
            conn.add_termination_listener(on_terminate)
            try:
                await conn.add_listener(channel, on_notify)
                if not first:
                    log.info("bus_reconnected", channel=channel)
                    yield WAKEUP_RECONNECT
                first = False
                while not lost.is_set():
                    try:
                        yield await asyncio.wait_for(queue.get(), timeout=interval)
                    except TimeoutError:
                        if not await _alive(conn):
                            break
                        yield WAKEUP_TIMER
            finally:
                with contextlib.suppress(Exception):
                    await conn.close(timeout=2)

    async def close(self) -> None:
        if self._pub is not None and not self._pub.is_closed():
            await self._pub.close()
        self._pub = None


async def _alive(conn: asyncpg.Connection) -> bool:
    try:
        await asyncio.wait_for(conn.execute("SELECT 1"), timeout=5)
    except (OSError, TimeoutError, asyncpg.PostgresError, asyncpg.InterfaceError):
        return False
    return True
