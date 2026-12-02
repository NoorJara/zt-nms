# ruff: noqa: E501
"""Inside the KEPT isolated environment of the correlation walk: point C1-24-XXX's SAFE console to a
Telnet server (line 2001), saved on the node like the operator saves it. Synthetic; isolated DB only.
``python /t/corr_telnet_env.py point|access|history|observe|cancel``. ``observe`` renews the synthetic port-down sample of
zd-acc1, as a poller would on its next pass (this environment runs none)."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, text

from ztnms.core import auth, series
from ztnms.core import console as console_inv
from ztnms.core import diagnosis as store
from ztnms.core.audit import Actor, record
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    Alert,
    AppUser,
    CatalogItem,
    CliCredential,
    ConsoleServer,
    MonitoredItem,
    Node,
)
from ztnms.core.roles import UserRole
from ztnms.modules.alerting import service as alerting
from ztnms.modules.cli import console
from ztnms.modules.cli import diagnosis as executor
from ztnms.modules.cli.access import encrypt_secret


async def cancel(settings: Settings, factory, node_id: int, settle_s: float) -> dict[str, object]:  # type: ignore[no-untyped-def]
    """A diagnosis cancelled in the middle of a command on a line that answers slowly, with a second
    request made while the first is still closing."""
    console.LINE_SETTLE_S = settle_s

    async def start() -> tuple[int, asyncio.Task]:  # type: ignore[type-arg]
        async with factory() as db:
            row = await store.create_adhoc(db, node_id, origin="api", goal="full")
            rid = row.id
            await db.commit()
        return rid, asyncio.create_task(executor.run(factory, settings, rid))

    async def reserved() -> list[str]:
        async with factory() as db:
            return list((await db.execute(text("SELECT state FROM console_line WHERE line_key LIKE '%2001'"))).scalars())  # fmt: skip

    first, task = await start()
    for _ in range(300):
        if await reserved():
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(4)
    asked = datetime.now(UTC)
    task.cancel()
    await asyncio.sleep(0.2)
    while_closing = await reserved()
    second, other = await start()
    try:
        await task
        cancelled = False
    except asyncio.CancelledError:
        cancelled = True
    done = datetime.now(UTC)
    after = await reserved()
    await other
    out: dict[str, object] = {
        "settle_s": settle_s, "cancelled": cancelled, "line_while_closing": while_closing,
        "line_after_first": after, "seconds_to_close": round((done - asked).total_seconds(), 1),
    }  # fmt: skip
    async with factory() as db:
        for label, rid in (("first", first), ("second", second)):
            got = (await db.execute(text("SELECT status, conclusion, attempts FROM node_diagnosis WHERE id = :i"), {"i": rid})).one()  # fmt: skip
            safe = next((a for a in got.attempts or [] if a["route"] == "safe"), None)
            out[label] = {"status": got.status, "safe": safe and safe["outcome"], "detail": safe and safe["detail"]}  # fmt: skip
        out["line_at_end"] = await reserved()
        await db.execute(text("DELETE FROM console_line WHERE line_key LIKE '%2001'"))
        await db.commit()
    return out


async def main(command: str) -> dict[str, object]:
    settings = Settings()
    if settings.db_name != "ztnms_iso_corr":
        sys.exit(f"refusing to run on {settings.db_name!r}")
    engine = create_engine(settings, pool_size=3)
    async with create_session_factory(engine)() as db:
        node = (await db.execute(select(Node).where(Node.display_name == "C1-24-XXX"))).scalar_one()
        out: dict[str, object] = {"node": node.id, "cli_method_before": node.cli_method}
        if command == "point":
            server = (
                await db.execute(
                    select(ConsoleServer).where(ConsoleServer.name == "corr-consola-telnet")
                )
            ).scalar_one_or_none()
            if server is None:
                server = await console_inv.save_server(
                    db,
                    server=None,
                    name="corr-consola-telnet",
                    host="172.31.10.140",
                    method="telnet",
                    credential_id=None,
                )
            cred = (
                await db.execute(select(CliCredential).where(CliCredential.name == "corr-equipo"))
            ).scalar_one()
            await console_inv.assign(db, node, server.id, 2001, cred.id)
            await record(
                db,
                Actor(None, "ope.sintetico"),
                "node.console_line",
                object_type="node",
                object_id=node.id,
                summary="línea 2001 en corr-consola-telnet (sintético)",
            )
            out |= {
                "server": server.name,
                "host": server.host,
                "method": server.method,
                "port": node.console_port,
                "cli_method": node.cli_method,
            }
        elif command == "cancel":
            out |= await cancel(
                settings, create_session_factory(engine), node.id, float(sys.argv[2])
            )
        elif command == "history":
            # an earlier fall of the same port, already recovered, inside the same window
            owner = (
                await db.execute(select(Node).where(Node.display_name == "zd-acc1"))
            ).scalar_one()
            mon = (
                await db.execute(
                    select(MonitoredItem).join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == owner.id, CatalogItem.instance == "GigabitEthernet0/9/1")
                )
            ).scalar_one()  # fmt: skip
            now = datetime.now(UTC)
            for minutes, state, oid in (
                (8, "down", "1.3.6.1.6.3.1.1.5.3"),
                (6, "up", "1.3.6.1.6.3.1.1.5.4"),
            ):
                at = now - timedelta(minutes=minutes)
                await series.write_status(db, at, [(mon.id, state)])
                await alerting.log_event(
                    db, "trap", f"link{state.title()} desde zd-acc1 (SINTÉTICO)", node_id=owner.id, severity="warning", at=at,
                    payload={"trap_oid": oid, "source": "172.31.10.17", "synthetic": True, "varbinds": [{"name": "ifDescr", "value": "GigabitEthernet0/9/1", "oid": "1.3.6.1.2.1.2.2.1.2.901"}]},
                )  # fmt: skip
            out |= {"earlier_fall": (now - timedelta(minutes=8)).isoformat()}
        elif command == "access":
            # a reader for the browser check and a credential the device rejects
            # recreated every time: each run writes a new password to the access file
            await db.execute(delete(AppUser).where(AppUser.username == "lector"))
            await auth.create_user(
                db,
                "lector",
                os.environ["READER_PASSWORD"],
                UserRole.VIEWER,
                must_change_password=False,
            )
            wrong = (
                await db.execute(
                    select(CliCredential).where(CliCredential.name == "corr-equipo-erronea")
                )
            ).scalar_one_or_none()
            if wrong is None:
                wrong = CliCredential(
                    name="corr-equipo-erronea",
                    username="ztlab",
                    secret_enc=encrypt_secret(
                        SecretBox(settings.secret_key), "no-es-la-clave", None
                    ),
                )
                db.add(wrong)
                await db.flush()
            good = (
                await db.execute(select(CliCredential).where(CliCredential.name == "corr-equipo"))
            ).scalar_one()
            server = (
                await db.execute(
                    select(ConsoleServer).where(ConsoleServer.name == "corr-consola-telnet")
                )
            ).scalar_one()
            out |= {"good": good.id, "wrong": wrong.id, "server": server.id}
        else:
            owner = (
                await db.execute(select(Node).where(Node.display_name == "zd-acc1"))
            ).scalar_one()
            mon = (
                await db.execute(
                    select(MonitoredItem).join(CatalogItem, CatalogItem.id == MonitoredItem.catalog_item_id)
                    .where(CatalogItem.node_id == owner.id, CatalogItem.instance == "GigabitEthernet0/9/1")
                )
            ).scalar_one()  # fmt: skip
            now = datetime.now(UTC)
            mon.last_text, mon.last_at, mon.last_polled_at = "down", now, now
            await series.write_status(db, now, [(mon.id, "down")])
            await alerting.log_event(
                db, "trap", "linkDown desde zd-acc1 (SINTÉTICO)", node_id=owner.id, severity="warning",
                payload={"trap_oid": "1.3.6.1.6.3.1.1.5.3", "trap_name": "linkDown", "source": "172.31.10.17", "synthetic": True, "varbinds": [{"name": "ifDescr", "value": "GigabitEthernet0/9/1", "oid": "1.3.6.1.2.1.2.2.1.2.901"}]},
            )  # fmt: skip
            # the interface alarm made from that sample opens again inside this episode's window
            for old in (
                await db.execute(select(Alert).where(Alert.node_id == owner.id, Alert.item_id == mon.catalog_item_id, Alert.state != "resolved"))
            ).scalars():  # fmt: skip
                old.state, old.resolved_at = "resolved", now
            out |= {"observed_at": now.isoformat()}
        await db.commit()
    await engine.dispose()
    return out


print(json.dumps(asyncio.run(main(sys.argv[1])), ensure_ascii=False))
