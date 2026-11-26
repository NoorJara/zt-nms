"""Optional ntfy notification (ADR-036): how many alerts are open, by severity. NOTHING ELSE.

The message never carries node, site, metric or alert names (a public ntfy.sh topic has no
authentication: anyone who knows its name can read it). It is off unless ZTNMS_NTFY_URL and
ZTNMS_NTFY_TOPIC are set; the topic and the token come only from the environment and are never
logged. A message goes out when the counts change, at most once per ``ntfy_min_interval_s``, plus
one "all clear" when the last alert closes."""

from __future__ import annotations

import asyncio
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ztnms.core import dashboard
from ztnms.core.config import Settings
from ztnms.core.logging import get_logger
from ztnms.core.models import AppSetting

log = get_logger("ztnms.alerting")
STATE_KEY = "alerting.ntfy_last"


@dataclass(frozen=True, slots=True)
class Counts:
    critical: int
    warning: int
    info: int

    @property
    def total(self) -> int:
        return self.critical + self.warning + self.info


def enabled(settings: Settings) -> bool:
    if not (settings.ntfy_url.strip() and settings.ntfy_topic.strip()):
        return False
    return urlparse(settings.ntfy_url).scheme in ("http", "https")


def message(c: Counts) -> tuple[str, str, str]:
    """(title, body, priority): counts only."""
    if c.total == 0:
        return "zt-nms", "Sin alertas activas.", "default"
    parts = []
    if c.critical:
        parts.append(f"{c.critical} críticas")
    if c.warning:
        parts.append(f"{c.warning} avisos")
    if c.info:
        parts.append(f"{c.info} informativas")
    return (
        "zt-nms",
        "Alertas activas: " + ", ".join(parts) + ".",
        "urgent" if c.critical else "high",
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: urllib would forward the headers (ntfy bearer token) to the new host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _post(url: str, body: str, title: str, priority: str, token: str) -> int:
    headers = {
        "Title": title,
        "Priority": priority,
        "Tags": "warning",
        "Content-Type": "text/plain",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers=headers, method="POST")  # noqa: S310
    with _OPENER.open(req, timeout=5) as resp:  # scheme checked in enabled(); 3xx raises HTTPError
        return int(resp.status)


class Notifier:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        *,
        clock: Callable[[], float] = time.time,
        sender: Callable[..., Any] | None = None,
    ) -> None:
        self.factory = factory
        self.settings = settings
        self.clock = clock
        self.sender = sender or _post
        self.last: dict[str, Any] | None = None  # {"counts": [c, w, i], "at": epoch}

    async def _load(self, db: AsyncSession) -> None:
        if self.last is None:
            row = await db.get(AppSetting, STATE_KEY)
            self.last = dict(row.value) if row is not None and isinstance(row.value, dict) else {}

    async def _save(self, db: AsyncSession) -> None:
        row = await db.get(AppSetting, STATE_KEY)
        if row is None:
            row = AppSetting(key=STATE_KEY, description="ntfy: último conteo enviado")
            db.add(row)
        row.value = self.last
        await db.commit()

    async def tick(self) -> bool:
        """Send if due. Returns True when a message went out."""
        if not enabled(self.settings):
            return False
        async with self.factory() as db:
            await self._load(db)
            raw = await dashboard.alert_counts(db)
            counts = Counts(raw["critical"], raw["warning"], raw["info"])
            last = self.last or {}
            previous = last.get("counts")
            now = self.clock()
            if previous == [counts.critical, counts.warning, counts.info]:
                return False
            if previous is None and counts.total == 0:
                return False  # nothing was ever open: no "all clear" to announce
            if now - float(last.get("at", 0)) < self.settings.ntfy_min_interval_s:
                return False  # changed, but too soon after the last message: next pass
            title, body, priority = message(counts)
            url = f"{self.settings.ntfy_url.rstrip('/')}/{quote(self.settings.ntfy_topic.strip())}"
            try:
                status = await asyncio.to_thread(
                    self.sender,
                    url,
                    body,
                    title,
                    priority,
                    self.settings.ntfy_token.get_secret_value(),
                )
            except (urllib.error.URLError, OSError, ValueError) as exc:
                # no URL, no topic, no token in logs; the HTTP code says WHY (a 3xx means the
                # configured URL redirects: it is not followed, use the final URL)
                log.warning(
                    "ntfy_failed",
                    error=type(exc).__name__,
                    status=exc.code if isinstance(exc, urllib.error.HTTPError) else None,
                )
                return False
            if not 200 <= int(status) < 300:
                log.warning("ntfy_failed", status=int(status))
                return False
            self.last = {"counts": [counts.critical, counts.warning, counts.info], "at": now}
            await self._save(db)
            log.info(
                "ntfy_sent", critical=counts.critical, warning=counts.warning, info=counts.info
            )
            return True


__all__ = ["Counts", "Notifier", "enabled", "message"]
