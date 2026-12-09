# ruff: noqa: E501
"""M7: the optional ntfy notification against a LOCAL HTTP server (nothing goes to the internet):
off by default, counts only (never names), token as a header, throttled, all-clear, failures survive."""

import http.server
import threading
from collections.abc import AsyncIterator, Iterator

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ztnms.core.config import Settings
from ztnms.core.db import create_session_factory
from ztnms.core.models import AppSetting
from ztnms.modules.alerting import notify, service

SECRET_NAME = "nodo-secreto-ZZ904"


class Recorder:
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []
        self.status = 200


@pytest.fixture
def server() -> Iterator[tuple[str, Recorder]]:
    rec = Recorder()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", 0))
            rec.requests.append(
                {
                    "path": self.path,
                    "body": self.rfile.read(length).decode(),
                    "headers": dict(self.headers),
                }
            )
            self.send_response(rec.status)
            self.end_headers()

        def log_message(self, *args: object) -> None:  # keep the test output clean
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", rec
    srv.shutdown()
    srv.server_close()


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await db.execute(text("DELETE FROM alert WHERE dedup_key LIKE 'nt:%'"))
            await db.execute(delete(AppSetting).where(AppSetting.key == notify.STATE_KEY))
            await db.commit()

    await clean()
    yield f
    await clean()


async def _open(fac: async_sessionmaker[AsyncSession], key: str, severity: str) -> None:
    async with fac() as db:
        await service.open_alert(db, dedup_key=f"nt:{key}", source="rule", severity=severity,
                                 title=f"Interfaz caída — {SECRET_NAME}", node_id=None)  # fmt: skip
        await db.commit()


async def _close_all(fac: async_sessionmaker[AsyncSession]) -> None:
    async with fac() as db:
        await db.execute(text("UPDATE alert SET state = 'resolved' WHERE dedup_key LIKE 'nt:%'"))
        await db.commit()


def settings_for(url: str, **kw: object) -> Settings:
    return Settings(ntfy_url=url, ntfy_topic="topic-de-prueba", ntfy_min_interval_s=30, **kw)  # type: ignore[arg-type]


async def test_disabled_by_default_and_without_both_url_and_topic(
    fac: async_sessionmaker[AsyncSession], server: tuple[str, Recorder]
) -> None:
    url, rec = server
    await _open(fac, "a", "critical")
    for s in (
        Settings(),
        Settings(ntfy_url=url),
        Settings(ntfy_topic="x"),
        Settings(ntfy_url="file:///etc", ntfy_topic="x"),
    ):
        assert not notify.enabled(s)
        assert await notify.Notifier(fac, s).tick() is False
    assert rec.requests == []


async def test_message_has_counts_only_never_names_and_carries_the_token(
    fac: async_sessionmaker[AsyncSession], server: tuple[str, Recorder]
) -> None:
    url, rec = server
    await _open(fac, "a", "critical")
    await _open(fac, "b", "warning")
    await _open(fac, "c", "warning")
    n = notify.Notifier(fac, settings_for(url, ntfy_token=SecretStr("tk_secret123")))
    assert await n.tick() is True
    req = rec.requests[0]
    assert req["path"] == "/topic-de-prueba"
    body = str(req["body"])
    assert "1 críticas" in body
    assert "2 avisos" in body
    assert SECRET_NAME not in body  # never a name
    assert SECRET_NAME not in str(req["headers"])
    headers = req["headers"]
    assert isinstance(headers, dict)
    assert headers["Authorization"] == "Bearer tk_secret123"
    assert headers["Priority"] == "urgent"


async def test_throttle_change_detection_and_all_clear(
    fac: async_sessionmaker[AsyncSession], server: tuple[str, Recorder]
) -> None:
    url, rec = server
    clock = [1000.0]
    n = notify.Notifier(fac, settings_for(url), clock=lambda: clock[0])
    assert await n.tick() is False  # nothing open and nothing ever sent
    await _open(fac, "a", "warning")
    assert await n.tick() is True
    assert await n.tick() is False  # same counts: silent
    await _open(fac, "b", "critical")
    clock[0] += 10
    assert await n.tick() is False  # changed, but inside the minimum interval
    clock[0] += 25
    assert await n.tick() is True  # now it goes out
    await _close_all(fac)
    clock[0] += 60
    assert await n.tick() is True
    assert "Sin alertas activas" in str(rec.requests[-1]["body"])
    assert len(rec.requests) == 3
    # a restart does not resend the same state: it is remembered in the database
    again = notify.Notifier(fac, settings_for(url), clock=lambda: clock[0] + 600)
    assert await again.tick() is False


async def test_a_failing_server_is_survived_and_retried(
    fac: async_sessionmaker[AsyncSession], server: tuple[str, Recorder]
) -> None:
    url, rec = server
    rec.status = 500
    await _open(fac, "a", "critical")
    n = notify.Notifier(fac, settings_for(url))
    assert await n.tick() is False  # 500: not marked as sent
    rec.status = 200
    assert await n.tick() is True  # retried on the next pass
    dead = notify.Notifier(fac, Settings(ntfy_url="http://127.0.0.1:9", ntfy_topic="x"))
    await _close_all(fac)
    await _open(fac, "z", "warning")
    assert await dead.tick() is False  # nothing listening: no crash


def test_message_text() -> None:
    assert notify.message(notify.Counts(0, 0, 0))[1] == "Sin alertas activas."
    title, body, prio = notify.message(notify.Counts(2, 0, 1))
    assert (title, prio) == ("zt-nms", "urgent")
    assert body == "Alertas activas: 2 críticas, 1 informativas."
    assert notify.message(notify.Counts(0, 3, 0))[2] == "high"


async def test_a_redirecting_ntfy_url_fails_visibly_without_sending_the_token_elsewhere(
    fac: async_sessionmaker[AsyncSession], server: tuple[str, Recorder]
) -> None:
    """Notifier.tick() catches the HTTPError of a 3xx: the send counts as failed (retried on the
    next pass), nothing reaches the redirect target, and the log says the code but not the token."""
    from structlog.testing import capture_logs

    target_url, target = server
    source_hits: list[str] = []

    class Redirecting(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            source_hits.append(self.headers.get("Authorization", ""))
            self.send_response(307)
            self.send_header("Location", f"{target_url}/elsewhere")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    src = http.server.HTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=src.serve_forever, daemon=True).start()
    try:
        await _open(fac, "a", "critical")
        n = notify.Notifier(
            fac,
            settings_for(
                f"http://127.0.0.1:{src.server_address[1]}", ntfy_token=SecretStr("tk_x1")
            ),
        )
        with capture_logs() as logs:
            assert await n.tick() is False
    finally:
        src.shutdown()
        src.server_close()
    assert source_hits == ["Bearer tk_x1"]  # the configured server did get the request
    assert target.requests == []  # the redirect target got nothing, so no token either
    assert "counts" not in (n.last or {})  # not marked as sent: retried on the next pass
    failed = [e for e in logs if e["event"] == "ntfy_failed"]
    assert [(e["error"], e["status"]) for e in failed] == [("HTTPError", 307)]
    assert "tk_x1" not in repr(logs)
    assert "elsewhere" not in repr(logs)
