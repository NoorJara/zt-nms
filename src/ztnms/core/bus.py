"""Internal notification bus interface (ARCHITECTURE section 2).

Modules notify each other through the database. The default implementation (later milestone)
uses PostgreSQL ``LISTEN/NOTIFY``; this protocol lets it be swapped without touching callers.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol


class Bus(Protocol):
    async def publish(self, channel: str, payload: str) -> None:
        """Send a short notification (payload < 8000 bytes, PostgreSQL NOTIFY limit)."""
        ...

    def subscribe(self, channel: str) -> AsyncIterator[str]:
        """Yield payloads published on ``channel`` until the iterator is closed."""
        ...
