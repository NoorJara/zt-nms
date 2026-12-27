# ruff: noqa: PT018
"""SAFE console (ADR-094) against the simulated console server ``zt-lab-console`` (172.31.10.120).

Lines: 7001 ssh -> C1-24-XXX (Huawei), 7002 telnet -> C2-07-YYY (Cisco IOS XE), 7003 ssh -> wired to
C2-07-YYY. The devices behind them exist nowhere else on the network, so «the management does not
answer» is real. Needs ``make lab-up``."""

import secrets
import shutil
import subprocess
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncssh
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.integration import cli_lab
from tests.integration.test_ai_assistant import make_ctx, session
from ztnms.core import cli_credentials as pool
from ztnms.core import console as console_inv
from ztnms.core import inventory as inv
from ztnms.core import ssh_hostkeys as hk
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_session_factory
from ztnms.core.models import (
    AuditLog,
    CliCredential,
    ConsoleLine,
    ConsoleServer,
    Node,
    Site,
    SshHostKey,
)
from ztnms.modules.cli import console, service
from ztnms.modules.cli.access import encrypt_secret
from ztnms.modules.discovery.service import catalog

LAB_HOST = "172.31.10.120"
SITE = f"{cli_lab.SITE}-safe"
HUAWEI = "C1-24-XXX"
CISCO = "C2-07-YYY"


@pytest.fixture
async def fac(engine: AsyncEngine) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    f = create_session_factory(engine)

    async def clean() -> None:
        async with f() as db:
            await cli_lab.clean(db)
            await db.execute(delete(ConsoleServer).where(ConsoleServer.name.like("tc-safe%")))
            await db.execute(delete(ConsoleLine))
            await db.commit()

    await clean()
    service.reset_limits()
    yield f
    await clean()


async def _world(
    db: AsyncSession, settings: Settings, name: str, port: int, method: str, *, trusted: bool,
    ip: str = "198.18.77.1", profile: str = "huawei-vrp", status: str = "down",
) -> Node:  # fmt: skip
    """A node whose management does not answer, with a console line and its CLI credential."""
    box = SecretBox(settings.secret_key)
    site = (await db.execute(select(Site).where(Site.name == SITE))).scalar_one_or_none()
    if site is None:
        site = await inv.save_site(db, site=None, name=SITE)
    srv_cred = None
    if method == "ssh":
        srv_cred = CliCredential(
            name=f"{cli_lab.SITE}-safe-srv", username="ztconsole",
            secret_enc=encrypt_secret(box, "zt-lab-console-pass", None),
        )  # fmt: skip
        existing = (
            await db.execute(select(CliCredential).where(CliCredential.name == srv_cred.name))
        ).scalar_one_or_none()
        srv_cred = existing or srv_cred
        if existing is None:
            db.add(srv_cred)
            await db.flush()
    server = (
        await db.execute(select(ConsoleServer).where(ConsoleServer.name == f"tc-safe-{method}"))
    ).scalar_one_or_none() or await console_inv.save_server(
        db, server=None, name=f"tc-safe-{method}", host=LAB_HOST, method=method,
        credential_id=srv_cred.id if srv_cred else None,
    )  # fmt: skip
    dev = CliCredential(
        name=f"{cli_lab.SITE}-safe-{name}", username="ztlab",
        secret_enc=encrypt_secret(box, "zt-lab-cli-pass", None),
    )  # fmt: skip
    db.add(dev)
    await db.flush()
    node = await inv.create_node(
        db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE, cli_method=inv.CliMethod.NONE
    )
    await pool.set_chain(db, "node", node.id, [dev.id])
    node.sys_name, node.profile_id = name, profile
    node.mon_status, node.mon_status_at = status, datetime.now(UTC)
    node.mon_last_ok_at = datetime.now(UTC) - timedelta(hours=3)
    await console_inv.assign(db, node, server.id, port, dev.id)
    if method == "ssh" and trusted:
        key = await asyncssh.get_server_host_key(LAB_HOST, port)
        assert key is not None
        await hk.trust(
            db, node, port, key.get_fingerprint("sha256"), user_id=None, source="lab",
            key_type=key.algorithm.decode(), note="zt-lab-console (laboratorio)", scope="console",
        )  # fmt: skip
    await cli_lab.authorize(db, node)
    await db.commit()
    return node


def _spec(profile: str):  # type: ignore[no-untyped-def]
    return catalog().get(profile).cli  # type: ignore[union-attr]


async def test_telnet_line_reads_the_value_after_proving_the_device(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(
            db, settings, CISCO, 7002, "telnet", trusted=False, profile="cisco-iosxe"
        )
        before = await db.scalar(select(func.coalesce(func.max(AuditLog.id), 0)))
        read = await console.read_metric(db, settings, node, _spec("cisco-iosxe"), "cpu")
        assert read.ok, read
        assert read.value == 7.0 and read.unit == "%"
        assert read.command == "show processes cpu"
        assert "tc-safe-telnet" in read.via and "7002" in read.via and "telnet" in read.via
        assert read.at is not None and abs((datetime.now(UTC) - read.at).total_seconds()) < 60
        # exactly the row this call wrote: newer than before it, and of this node
        mine = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.action == "console.read",
                    AuditLog.id > before,
                    AuditLog.object_id == str(node.id),
                )
            )
        ).all()
        assert len(mine) == 1
        assert mine[0].after["ok"] is True  # type: ignore[index]
        assert mine[0].after["line"] == 7002  # type: ignore[index]


async def test_ssh_line_is_refused_until_its_host_key_is_accepted(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=False)
        read = await console.read_metric(db, settings, node, _spec("huawei-vrp"), "cpu")
        assert not read.ok and read.kind == "hostkey_unknown" and read.value is None
        await db.commit()
        keys = (
            (await db.execute(select(SshHostKey).where(SshHostKey.node_id == node.id)))
            .scalars()
            .all()
        )
        assert [(k.port, k.state) for k in keys] == [(7001, "pending")]  # seen, never trusted
        # an admin accepts it (the same «Confiar y continuar» of the node's page)
        await hk.trust(
            db,
            node,
            7001,
            keys[0].fingerprint,
            user_id=None,
            source="approved",
            key_type=keys[0].key_type,
            scope="console",
        )
        await db.commit()
        again = await console.read_metric(db, settings, node, _spec("huawei-vrp"), "cpu")
        assert again.ok and again.value == 17.0 and "7001" in again.via


async def test_a_line_wired_to_another_device_shows_no_value(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    """Port 7003 reaches C2-07-YYY; the node registered for it is C1-24-XXX."""
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7003, "ssh", trusted=True)
        read = await console.read_metric(db, settings, node, _spec("huawei-vrp"), "cpu")
        assert not read.ok and read.kind == "identity" and read.value is None
        assert CISCO in read.seen and HUAWEI not in read.seen


async def test_no_line_or_no_authorized_key_never_connects(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True)
        spec = _spec("huawei-vrp")
        with pytest.raises(console.CliRefusedError):
            await console.read_metric(db, settings, node, spec, "memoria")
        node.console_server_id = node.console_port = None
        with pytest.raises(console.ConsoleNotConfiguredError):
            await console.read_metric(db, settings, node, spec, "cpu")


async def test_a_line_is_one_node_and_a_server_with_lines_is_not_deleted(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=False)
        other = await inv.create_node(
            db, mgmt_ip="198.18.77.9", site_id=node.site_id, role=inv.NodeRole.PE
        )
        with pytest.raises(console_inv.ConsoleError, match="ya está asignada"):
            await console_inv.assign(db, other, node.console_server_id, 7001)
        with pytest.raises(console_inv.ConsoleError, match="puerto"):
            await console_inv.assign(db, other, node.console_server_id, None)
        server = await db.get(ConsoleServer, node.console_server_id)
        assert server is not None
        with pytest.raises(console_inv.ConsoleError, match="cuelgan"):
            await console_inv.delete_server(db, server)
        await console_inv.assign(db, node, None, None)
        await console_inv.delete_server(db, server)


# --- the chat: «CPU actual de X» / «Diagnostica X ahora» ---------------------------------


def _log(name: str) -> str:
    docker = shutil.which("docker") or "docker"
    cmd = [docker, "exec", "zt-lab-console", "sh", "-c", f"cat /var/log/zt-lab-cli/{name} 2>&1"]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False).stdout  # noqa: S603
    return "" if out.startswith("cat:") else out


def _forbidden() -> str:
    return _log("forbidden.log")


def _ctx_args() -> dict[str, Any]:
    from tests.integration.test_ai_assistant import perms
    from ztnms.core.roles import UserRole

    return {
        "role": UserRole.OPERATOR,
        "permissions": {**perms(), "cli.run": UserRole.OPERATOR},
        "modules": frozenset({"cli", "discovery", "alerting", "ai"}),
    }


async def _ask(settings: Settings, question: str) -> Any:
    from ztnms.core import audit
    from ztnms.modules.ai import chat, live

    async with session(settings) as db:
        ctx = await make_ctx(db, settings, **_ctx_args())
        ask = chat.ChatAsk(question=question)
        choice, needs = await chat.choose(ctx, ask)
        assert needs == []
        assert choice.proposal is not None  # writing never connects
        [device] = choice.proposal["candidates"]
        ctx.actor = audit.Actor(None, "operador", None)
        node = await db.get(Node, device["id"])
        assert node is not None
        goal = choice.proposal["goal"]
        return await live.confirmed(ctx, node, goal, secrets.token_urlsafe(18))


async def test_chat_reads_the_value_by_console_when_management_is_down_with_zero_alarms(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True)
        node.display_name = HUAWEI
        await db.commit()
    before = _log("console.log")
    report = await _ask(settings, f"CPU actual de {HUAWEI}")
    assert report.confidence == "confirmed", report.summary
    assert "17%" in report.summary
    assert "consola SAFE" in report.summary
    assert "7001" in report.summary
    assert "UTC" in report.summary
    assert report.scope["via"].startswith("consola SAFE")
    assert "diagnosis" in report.tools
    attempts = " | ".join(e.text for e in report.evidence)
    assert "SNMP" in attempts
    assert "consola SAFE: respondió" in attempts  # every attempt is shown, not only the last
    assert _forbidden() == ""
    assert "cmd 'display cpu-usage'" in _log("console.log").replace(before, "")


async def test_chat_uses_the_usual_path_and_never_opens_the_line_when_it_answers(
    fac: async_sessionmaker[AsyncSession], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ztnms.modules.cli import diagnosis as executor

    async def snmp_answers(db: Any, settings: Any, node: Any, goal: str, spec: Any) -> Any:
        now = datetime.now(UTC)
        return executor.Attempt("snmp", "ok", "respondió (CPU)", now, 0.1, "SNMP"), {
            "value": 23.0,
            "unit": "%",
        }

    monkeypatch.setattr(executor, "_snmp_attempt", snmp_answers)
    async with fac() as db:
        node = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True, status="up")
        node.display_name = HUAWEI
        await db.commit()
    before = _log("console.log")
    report = await _ask(settings, f"CPU actual de {HUAWEI}")
    assert "23%" in report.summary
    assert "SNMP" in report.summary
    assert report.scope["via"] == "SNMP"
    assert _log("console.log") == before  # no line was woken


async def test_chat_says_what_is_missing_without_a_line_and_for_a_wrong_line(
    fac: async_sessionmaker[AsyncSession], settings: Settings
) -> None:
    async with fac() as db:
        bare = await _world(db, settings, HUAWEI, 7001, "ssh", trusted=True)
        bare.display_name = HUAWEI
        await console_inv.assign(db, bare, None, None)
        wrong = await _world(db, settings, "C3-99-ZZZ", 7003, "ssh", trusted=True, ip="198.18.77.2")
        wrong.display_name = "C3-99-ZZZ"
        await db.commit()
    for name, needle in (
        (HUAWEI, "sin consola asignada"),
        ("C3-99-ZZZ", "Se esperaba C3-99-ZZZ. Revise la asignación o el cableado de la línea 7003"),
    ):
        report = await _ask(settings, f"CPU actual de {name}")
        text = report.summary + " ".join(e.text for e in report.evidence)
        assert needle in text, text
        assert "desconocido" in report.summary
        assert report.confidence == "insufficient"
        assert "%" not in report.summary.replace("(", "")  # no number is invented
