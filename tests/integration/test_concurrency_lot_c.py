"""Lote C of the phase-3 audit: races that a sequential happy-path test cannot show.

Each test opens SEVERAL real database sessions (own connections) and makes them cross at the point
where the old code was wrong, with a barrier that gives up after a second: with the lock the second
session cannot reach the barrier (it waits for the first), without it both arrive and the race
happens. Every test also reproduces the old behaviour, so a passing test proves that it was able
to fail.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from ztnms.core import auth, ssh_hostkeys
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppUser, ConsoleServer, Node, Site, SshHostKey
from ztnms.core.roles import UserRole
from ztnms.modules.cli import console


@pytest.fixture
async def pool(settings: Settings) -> AsyncIterator[AsyncEngine]:
    eng = create_engine(settings, pool_size=6)
    try:
        yield eng
    finally:
        await eng.dispose()


class Meet:
    """Two tasks meet here; if the other never comes (it waits for a lock) we go on after 1 s."""

    def __init__(self) -> None:
        self.barrier = asyncio.Barrier(2)
        self.met = False

    async def __call__(self) -> None:
        try:
            await asyncio.wait_for(self.barrier.wait(), 1.0)
            self.met = True
        except (TimeoutError, asyncio.BrokenBarrierError):
            pass


# ---- A8-01: two administrators disable each other -----------------------------------------------


async def _two_admins(pool: AsyncEngine) -> tuple[int, int]:
    tag = uuid.uuid4().hex[:8]
    async with create_session_factory(pool)() as db:
        a = await auth.create_user(db, f"lotc-a-{tag}", "Prueba-Synth-123", UserRole.ADMIN)
        b = await auth.create_user(db, f"lotc-b-{tag}", "Prueba-Synth-123", UserRole.ADMIN)
        await db.commit()
        return a.id, b.id


async def _drop_users(pool: AsyncEngine, ids: list[int]) -> None:
    async with create_session_factory(pool)() as db:
        await db.execute(delete(AppUser).where(AppUser.id.in_(ids)))
        await db.commit()


async def _each_disables_the_other(
    pool: AsyncEngine, monkeypatch: pytest.MonkeyPatch, ids: tuple[int, int], meet: Meet
) -> list[str]:
    a_id, b_id = ids

    async def counted(db: AsyncSession) -> int:
        # only these two count (other tests may leave admins in the database); then they cross
        stmt = select(AppUser.id).where(
            AppUser.id.in_([a_id, b_id]), AppUser.active, AppUser.role == "admin"
        )
        n = len((await db.execute(stmt)).all())
        await meet()
        return n

    monkeypatch.setattr(auth, "count_active_admins", counted)

    async def disable(other: int) -> str:
        async with create_session_factory(pool)() as db:
            user = await db.get(AppUser, other)
            assert user is not None
            try:
                await auth.update_user(db, user, active=False)
                await db.commit()
                return "disabled"
            except auth.AuthError:
                await db.rollback()
                return "refused"

    return list(await asyncio.gather(disable(b_id), disable(a_id)))


async def _active_of(pool: AsyncEngine, ids: tuple[int, int]) -> list[int]:
    async with create_session_factory(pool)() as db:
        rows = await db.execute(select(AppUser.id).where(AppUser.id.in_(ids), AppUser.active))
        return [r[0] for r in rows]


async def test_a8_01_two_admins_cannot_disable_each_other(
    pool: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = await _two_admins(pool)
    try:
        meet = Meet()
        outcome = await _each_disables_the_other(pool, monkeypatch, ids, meet)
        assert sorted(outcome) == ["disabled", "refused"], outcome  # exactly one was refused
        assert len(await _active_of(pool, ids)) == 1  # one of the two is still an administrator
        assert not meet.met  # the second one really waited for the first (it never got to count)
    finally:
        await _drop_users(pool, list(ids))


async def test_a8_01_the_old_code_left_no_administrator(
    pool: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same race WITHOUT the lock (``lock_admins`` replaced by a no-op) ends with none."""

    async def no_lock(_db: AsyncSession) -> None:
        return None

    monkeypatch.setattr(auth, "lock_admins", no_lock)
    ids = await _two_admins(pool)
    try:
        meet = Meet()
        outcome = await _each_disables_the_other(pool, monkeypatch, ids, meet)
        assert outcome == ["disabled", "disabled"]
        assert await _active_of(pool, ids) == []  # the defect: nobody is left
        assert meet.met  # both crossed at the barrier: the race really happened
    finally:
        await _drop_users(pool, list(ids))


# ---- A3-01: two approvals of different keys of the same node and port ---------------------------


async def _node_with_two_pending_keys(pool: AsyncEngine) -> tuple[int, int, int, int]:
    tag = uuid.uuid4().hex[:6]
    async with create_session_factory(pool)() as db:
        site = Site(name=f"lotc-{tag}")
        db.add(site)
        await db.flush()
        n = int(tag, 16) % 250 + 1
        node = Node(
            mgmt_ip=f"198.18.99.{n}", sys_name=f"lotc-{tag}", site_id=site.id, role="access"
        )
        db.add(node)
        await db.flush()
        keys = [
            SshHostKey(
                node_id=node.id,
                port=22,
                key_type="ssh-ed25519",
                state="pending",
                source="seen",
                fingerprint=f"SHA256:{tag}{i}{'A' * 36}",
            )
            for i in (1, 2)
        ]
        db.add_all(keys)
        await db.commit()
        return site.id, node.id, keys[0].id, keys[1].id


async def _drop_node(pool: AsyncEngine, site_id: int) -> None:
    async with create_session_factory(pool)() as db:
        await db.execute(delete(Node).where(Node.site_id == site_id))
        await db.execute(delete(ConsoleServer).where(ConsoleServer.name.like("lotc-%")))
        await db.execute(delete(Site).where(Site.id == site_id))
        await db.commit()


async def _approve_both(pool: AsyncEngine, k1: int, k2: int, meet: Meet) -> None:
    async def approve(key_id: int) -> None:
        async with create_session_factory(pool)() as db:
            row = await db.get(SshHostKey, key_id)
            assert row is not None
            await ssh_hostkeys.approve(db, key_id, row.fingerprint, None)
            await meet()  # decided, not committed yet
            await db.commit()

    await asyncio.gather(approve(k1), approve(k2))


async def _states(pool: AsyncEngine, node_id: int) -> list[str]:
    async with create_session_factory(pool)() as db:
        rows = await db.execute(select(SshHostKey.state).where(SshHostKey.node_id == node_id))
        return sorted(r[0] for r in rows)


async def test_a3_01_two_simultaneous_approvals_leave_one_trusted_key(pool: AsyncEngine) -> None:
    site_id, node_id, k1, k2 = await _node_with_two_pending_keys(pool)
    try:
        meet = Meet()
        await _approve_both(pool, k1, k2, meet)
        assert await _states(pool, node_id) == ["revoked", "trusted"]
        assert not meet.met  # the second approval waited for the first
    finally:
        await _drop_node(pool, site_id)


async def test_a3_01_the_old_code_left_two_trusted_keys(
    pool: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same race with the per-node lock removed: the original defect, reproduced."""
    real_execute = AsyncSession.execute

    async def without_lock(self: AsyncSession, statement: Any, *a: Any, **k: Any) -> Any:
        if "pg_advisory_xact_lock(hashtext" in str(statement):
            return None
        return await real_execute(self, statement, *a, **k)

    monkeypatch.setattr(AsyncSession, "execute", without_lock)
    site_id, node_id, k1, k2 = await _node_with_two_pending_keys(pool)
    try:
        meet = Meet()
        await _approve_both(pool, k1, k2, meet)
        assert await _states(pool, node_id) == ["trusted", "trusted"]  # the defect
        assert meet.met
    finally:
        monkeypatch.undo()
        await _drop_node(pool, site_id)


# ---- A3-04: SAFE writes its identity into node.attrs after waiting for the line -----------------


async def _node_with_line(pool: AsyncEngine) -> tuple[int, int]:
    tag = uuid.uuid4().hex[:6]
    async with create_session_factory(pool)() as db:
        site = Site(name=f"lotc-{tag}")
        db.add(site)
        await db.flush()
        n = int(tag, 16) % 250 + 1
        server = ConsoleServer(name=f"lotc-{tag}", host="198.18.97.1", method="ssh")
        db.add(server)
        await db.flush()
        node = Node(
            console_server_id=server.id,
            mgmt_ip=f"198.18.98.{n}",
            sys_name=f"lotc-{tag}",
            site_id=site.id,
            role="access",
            attrs={"given_name": "antes"},
            console_port=2001,
        )
        db.add(node)
        await db.commit()
        return site.id, node.id


IDENT = {
    "at": "2026-12-26T00:00:00+00:00",
    "line": 2001,
    "server": "s",
    "host": "h",
    "method": "ssh",
    "prompt": "<PE1>",
}
IMPORT_REVIEW = 'UPDATE node SET attrs = attrs || \'{"import_review": "x"}\'::jsonb WHERE id = :i'


async def _change_meanwhile(pool: AsyncEngine, node_id: int, sql: str) -> None:
    async with create_session_factory(pool)() as other:
        await other.execute(text(sql), {"i": node_id})
        await other.commit()


async def _attrs(pool: AsyncEngine, node_id: int) -> dict[str, Any]:
    async with create_session_factory(pool)() as db:
        return (await db.execute(select(Node.attrs).where(Node.id == node_id))).scalar_one()


async def test_a3_04_the_console_identity_does_not_erase_what_changed_meanwhile(
    pool: AsyncEngine,
) -> None:
    site_id, node_id = await _node_with_line(pool)
    try:
        async with create_session_factory(pool)() as s1:
            node = await s1.get(Node, node_id)  # what the session had before waiting for the line
            assert node is not None
            await s1.commit()  # the session commits, then waits for the console...
            await _change_meanwhile(pool, node_id, IMPORT_REVIEW)  # ...meanwhile another writes
            assert await console.record_console_identity(s1, node, dict(IDENT))
            await s1.commit()
        attrs = await _attrs(pool, node_id)
        assert attrs["import_review"] == "x"  # the other change survives
        assert attrs["console_identity"]["prompt"] == "<PE1>"
        assert attrs["given_name"] == "antes"
    finally:
        await _drop_node(pool, site_id)


async def test_a3_04_the_old_write_erased_the_change(pool: AsyncEngine) -> None:
    """The original read-modify-write on a stale copy, reproduced: it drops the other change."""
    site_id, node_id = await _node_with_line(pool)
    try:
        async with create_session_factory(pool)() as s1:
            node = await s1.get(Node, node_id)
            assert node is not None
            await s1.commit()
            await _change_meanwhile(pool, node_id, IMPORT_REVIEW)
            node.attrs = {**(node.attrs or {}), "console_identity": dict(IDENT)}  # the old code
            await s1.commit()
        assert "import_review" not in await _attrs(pool, node_id)  # the defect
    finally:
        await _drop_node(pool, site_id)


async def test_a3_04_an_identity_for_a_line_that_was_reassigned_is_not_recorded(
    pool: AsyncEngine,
) -> None:
    site_id, node_id = await _node_with_line(pool)
    try:
        async with create_session_factory(pool)() as s1:
            node = await s1.get(Node, node_id)
            assert node is not None
            await s1.commit()
            sql = "UPDATE node SET console_port = 2002 WHERE id = :i"
            await _change_meanwhile(pool, node_id, sql)
            assert not await console.record_console_identity(s1, node, dict(IDENT))  # line 2001
            await s1.commit()
        assert "console_identity" not in await _attrs(pool, node_id)
    finally:
        await _drop_node(pool, site_id)


# ---- A6-04: a late recovery must not close an incident that appeared again ----------------------


async def test_a6_04_a_late_recovery_does_not_close_a_new_occurrence(pool: AsyncEngine) -> None:
    from ztnms.modules.alerting import trap_engine
    from ztnms.modules.alerting import trap_rules as logic

    base = "1.3.6.1.4.1.99999.0"
    tag = uuid.uuid4().hex[:6]
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    definition = {"mode": "once", "recovery_oid": f"{base}.2"}

    def event(i: int, seconds: int, oid: str) -> logic.Event:
        return logic.Event(i, t0 + timedelta(seconds=seconds), node_id, None, oid, [], "equipo")

    site_id, node_id = await _node_with_line(pool)
    async with create_session_factory(pool)() as db:
        row = await db.execute(
            text(
                "INSERT INTO trap_rule (name, family, enabled, severity, trap_oid, definition) "
                "VALUES (:n, 'lotc', true, 'warning', :o, CAST(:d AS jsonb)) RETURNING id"
            ),
            {"n": f"lotc-{tag}", "o": f"{base}.1", "d": json.dumps(definition)},
        )
        rule_id = int(row.scalar_one())
        await db.commit()
    try:
        rule = logic.Rule(
            rule_id,
            f"lotc-{tag}",
            "lotc",
            "warning",
            f"{base}.1",
            logic.Definition.model_validate(definition),
        )
        first = int(uuid.uuid4().int % 10**9)
        async with create_session_factory(pool)() as db:
            await trap_engine.apply(db, event(first + 1, 0, f"{base}.1"), [rule])  # it opens
            await trap_engine.apply(db, event(first + 3, 20, f"{base}.1"), [rule])  # shows again
            await db.commit()
            assert len(await trap_engine.open_alarms(db, rule_id)) == 1  # it is open
        async with create_session_factory(pool)() as db:
            # the recovery of second 10 is applied LATE (a retry keeps the time of the event)
            await trap_engine.apply(db, event(first + 2, 10, f"{base}.2"), [rule])
            await db.commit()
            alerts = await trap_engine.open_alarms(db, rule_id)
        assert len(alerts) == 1  # the incident that appeared again at second 20 stays open
    finally:
        async with create_session_factory(pool)() as db:
            await db.execute(
                text("DELETE FROM alert WHERE rule_key = :k"), {"k": f"traprule:{rule_id}"}
            )
            await db.execute(text("DELETE FROM trap_rule WHERE id = :i"), {"i": rule_id})
            await db.commit()
        await _drop_node(pool, site_id)


# ---- A6-06: editing a rule must not reuse what the old definition counted or opened -----------


async def test_a6_06_an_edited_rule_does_not_inherit_hits_or_open_alarms(pool: AsyncEngine) -> None:
    from ztnms.modules.alerting import trap_engine
    from ztnms.modules.alerting import trap_rules as logic

    base = "1.3.6.1.4.1.99999.0"
    tag = uuid.uuid4().hex[:6]
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    site_id, node_id = await _node_with_line(pool)

    def cond(value: str) -> dict[str, str]:
        return {"oid": f"{base}.9", "kind": "text", "op": "eq", "value": value}

    def event(i: int, seconds: int, value: str) -> logic.Event:
        varbinds = [{"oid": f"{base}.9", "type": "OctetString", "value": value}]
        return logic.Event(i, t0 + timedelta(seconds=seconds), node_id, None, f"{base}.1",
                           varbinds, "equipo")  # fmt: skip

    old = {"mode": "count", "count": 2, "window_s": 600, "conditions": [cond("A")]}
    new = {"mode": "count", "count": 3, "window_s": 600, "conditions": [cond("B")]}
    async with create_session_factory(pool)() as db:
        row = await db.execute(
            text(
                "INSERT INTO trap_rule (name, family, enabled, severity, trap_oid, definition) "
                "VALUES (:n, 'lotc', true, 'warning', :o, CAST(:d AS jsonb)) RETURNING id"
            ),
            {"n": f"lotc-{tag}", "o": f"{base}.1", "d": json.dumps(old)},
        )
        rule_id = int(row.scalar_one())
        await db.commit()

    def as_rule(d: dict[str, Any]) -> logic.Rule:
        return logic.Rule(rule_id, f"lotc-{tag}", "lotc", "warning", f"{base}.1",
                          logic.Definition.model_validate(d))  # fmt: skip

    first = int(uuid.uuid4().int % 10**9)
    try:
        async with create_session_factory(pool)() as db:
            # two A traps open the old rule's alarm; a third A is still counted by it
            for i in (1, 2):
                await trap_engine.apply(db, event(first + i, i, "A"), [as_rule(old)])
            await db.commit()
            first_alarm = (await trap_engine.open_alarms(db, rule_id))[0].id
            # the operator edits it to «3 traps B»
            await trap_engine.retire(db, rule_id)
            await db.commit()
            # one B trap: the new definition must not open (nothing before counted for it)
            await trap_engine.apply(db, event(first + 3, 3, "B"), [as_rule(new)])
            await db.commit()
            alarms = await trap_engine.open_alarms(db, rule_id)
            counts = {a.id: a.detail.get("count") for a in alarms}
        assert counts == {first_alarm: 2}  # untouched: the B trap did not join the old alarm
        async with create_session_factory(pool)() as db:
            for i in (4, 5):
                await trap_engine.apply(db, event(first + i, i, "B"), [as_rule(new)])
            await db.commit()
            alarms = await trap_engine.open_alarms(db, rule_id)
        assert len(alarms) == 2  # the third B opens its own alarm, explained by the new rule
    finally:
        async with create_session_factory(pool)() as db:
            await db.execute(
                text("DELETE FROM alert WHERE rule_key = :k"), {"k": f"traprule:{rule_id}"}
            )
            await db.execute(text("DELETE FROM trap_rule WHERE id = :i"), {"i": rule_id})
            await db.commit()
        await _drop_node(pool, site_id)
