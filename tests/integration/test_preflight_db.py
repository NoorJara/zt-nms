"""Pre-update check against REAL schemas (scratch database migrated to an old revision).

Real: Postgres, the Alembic migrations (0046/0047 → 0048 → head), the read-only reader and the
analysis. Synthetic: the rows (documentation addresses 198.18.0.0/15). Nothing here starts
the application or touches the development database.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command

from ztnms.core import preflight as pf
from ztnms.core import preflight_cli as cli
from ztnms.core.config import Settings
from ztnms.core.migrations import alembic_config

SCRATCH = "ztnms_preflight"


class Db:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def sql(self, db: str, text: str, *args: Any) -> list[asyncpg.Record]:
        async def go() -> list[asyncpg.Record]:
            conn = await asyncpg.connect(
                host=self.s.db_host,
                port=self.s.db_port,
                user=self.s.db_user,
                password=self.s.db_password.get_secret_value(),
                database=db,
            )
            try:
                return await conn.fetch(text, *args)
            finally:
                await conn.close()

        return asyncio.run(go())


@pytest.fixture
def scratch(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Db]:
    db = Db(settings)
    db.sql("postgres", f'DROP DATABASE IF EXISTS "{SCRATCH}"')
    db.sql("postgres", f'CREATE DATABASE "{SCRATCH}"')
    monkeypatch.setenv("ZTNMS_DB_HOST", settings.db_host)
    monkeypatch.setenv("ZTNMS_DB_PORT", str(settings.db_port))
    monkeypatch.setenv("ZTNMS_DB_USER", settings.db_user)
    monkeypatch.setenv("ZTNMS_DB_PASSWORD", settings.db_password.get_secret_value())
    monkeypatch.setenv("ZTNMS_DB_NAME", SCRATCH)
    try:
        yield db
    finally:
        db.sql("postgres", f'DROP DATABASE IF EXISTS "{SCRATCH}"')


def upgrade(to: str) -> None:
    command.upgrade(alembic_config(Settings(db_name=SCRATCH)), to)


def seed(db: Db, *, telnet: bool = False) -> None:
    db.sql(SCRATCH, "INSERT INTO site (name) VALUES ('s1')")
    # the dated «report» transition of the old versions (ADR-070), covering these nodes
    db.sql(
        SCRATCH,
        "INSERT INTO app_setting (key, value) VALUES "
        "('ssh.hostkey_report_until', to_jsonb('2099-12-31'::text)), "
        "('ssh.hostkey_report_max_node', to_jsonb(100000))",
    )
    db.sql(
        SCRATCH,
        "INSERT INTO cli_credential (name, username, secret_enc) VALUES ('c', 'u', '\\x00')",
    )
    db.sql(
        SCRATCH,
        "INSERT INTO cli_credential_link (scope, scope_id, credential_id) SELECT 'default', 0, id FROM cli_credential",
    )
    for i, ip in enumerate(("198.18.0.1", "198.18.0.2", "198.18.0.3"), start=1):
        method = "telnet" if telnet and i == 3 else "ssh"
        db.sql(
            SCRATCH,
            "INSERT INTO node (site_id, mgmt_ip, role, cli_method) SELECT id, $1::inet, 'acsr', $2 FROM site",
            ip,
            method,
        )


def snapshot_of_data(db: Db) -> dict[str, Any]:
    rows = db.sql(SCRATCH, "SELECT count(*) AS n FROM node")[0]["n"]
    rev = [
        r["version_num"]
        for r in db.sql(SCRATCH, "SELECT version_num FROM alembic_version ORDER BY 1")
    ]
    xmin = db.sql(SCRATCH, "SELECT max(xmin::text::bigint) AS x FROM node")[0]["x"]
    return {"nodes": rows, "rev": rev, "xmin": xmin}


def test_preflight_reads_an_old_schema_without_changing_it_and_is_idempotent(
    scratch: Db, tmp_path: Path
) -> None:
    upgrade("0046")
    seed(scratch)
    scratch.sql(SCRATCH, "INSERT INTO ssh_host_key (node_id, port, fingerprint, state, source) "
                         "SELECT id, 22, 'SHA256:x', 'trusted', 'approved' FROM node WHERE mgmt_ip = '198.18.0.1'")  # fmt: skip
    before = snapshot_of_data(scratch)
    first = cli.analyze_or_incomplete("0.18.0")
    second = cli.analyze_or_incomplete("0.18.0")
    assert first.report_id == second.report_id
    assert snapshot_of_data(scratch) == before  # nothing written, nothing migrated
    assert first.exit_code == pf.EXIT_LOSS
    lost = sorted(
        f["target"] for f in first.findings if f["severity"] == "loss" and f["purpose"] == "ssh"
    )
    assert lost == ["198.18.0.2:22", "198.18.0.3:22"]  # per destination: node 1 keeps its key


def test_the_reader_cannot_write(scratch: Db) -> None:
    upgrade("0046")

    async def attempt() -> None:
        conn = await asyncpg.connect(
            host=os.environ["ZTNMS_DB_HOST"], port=int(os.environ["ZTNMS_DB_PORT"]),
            user=os.environ["ZTNMS_DB_USER"], password=os.environ["ZTNMS_DB_PASSWORD"],
            database=SCRATCH, server_settings={"default_transaction_read_only": "on"},
        )  # fmt: skip
        try:
            await conn.execute("INSERT INTO site (name) VALUES ('x')")
        finally:
            await conn.close()

    with pytest.raises(asyncpg.ReadOnlySQLTransactionError):
        asyncio.run(attempt())


def test_the_jump_from_0047_to_0048_matches_what_the_real_migration_does(scratch: Db) -> None:
    """Predicted by the preflight on 0047, then verified by really migrating to head."""
    upgrade("0047")
    seed(scratch, telnet=True)
    scratch.sql(
        SCRATCH,
        "INSERT INTO node_cli_consent (node_id, kind, binding, username) SELECT id, 'telnet', "
        "jsonb_build_object('host', '198.18.0.3', 'port', 23), 'ana' FROM node WHERE mgmt_ip = '198.18.0.3'",
    )
    report = cli.analyze_or_incomplete("0.19.0")
    telnet = [f for f in report.findings if f["purpose"] == "telnet"]
    assert [(f["target"], f["severity"]) for f in telnet] == [("198.18.0.3:23", "loss")]

    upgrade("heads")  # the real thing
    row = scratch.sql(
        SCRATCH, "SELECT binding, username FROM node_cli_consent WHERE kind = 'telnet'"
    )
    assert all(r["binding"] is None and r["username"] is None for r in row)  # voided, as foreseen
    after = cli.analyze_or_incomplete(cli.target_version())
    result = pf.compare_after(report.to_json(), after)
    assert result["unexpected"] == []
    assert ("telnet", "198.18.0.3:23") in {(i["purpose"], i["target"]) for i in result["foreseen"]}


def test_trap_profiles_dedicated_shared_and_default(scratch: Db) -> None:
    """Same schema before and after ADR-112: the VERSION tells which rule ran (no migration)."""
    upgrade("heads")
    seed(scratch)
    q = scratch.sql
    q(SCRATCH, "INSERT INTO snmp_credential (name, version, secret_enc, use_for_traps) VALUES ('shared', 'v2c', '\\x00', true), ('own', 'v2c', '\\x00', false)")  # fmt: skip
    q(SCRATCH, "INSERT INTO app_setting (key, value) SELECT 'snmp.default_credential_id', to_jsonb(id) FROM snmp_credential WHERE name = 'shared'")  # fmt: skip
    q(SCRATCH, "UPDATE node SET snmp_credential_id = (SELECT id FROM snmp_credential WHERE name = 'own') WHERE mgmt_ip = '198.18.0.2'")  # fmt: skip
    old = cli.analyze_or_incomplete("0.19.0")  # before ADR-112
    traps = {f["target"]: f["severity"] for f in old.findings if f["purpose"] == "trap"}
    assert traps == {
        "trap v2c desde 198.18.0.2": "loss"
    }  # node 1 and 3 inherit the flagged default
    new = cli.analyze_or_incomplete("0.19.1")
    assert [f for f in new.findings if f["purpose"] == "trap"] == []


def test_an_unreachable_database_is_incomplete_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZTNMS_DB_HOST", "127.0.0.1")
    monkeypatch.setenv("ZTNMS_DB_PORT", "1")
    monkeypatch.setenv("ZTNMS_DB_USER", "x")
    monkeypatch.setenv("ZTNMS_DB_PASSWORD", "never-printed")
    report = cli.analyze_or_incomplete("0.18.0")
    assert report.exit_code == pf.EXIT_INCOMPLETE
    assert "never-printed" not in json.dumps(report.to_json())


def test_acknowledgement_is_exact_expires_and_grants_nothing(
    scratch: Db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse
    import time

    upgrade("0046")
    seed(scratch)
    ns = argparse.Namespace(
        format="json",
        old_version="0.18.0",
        dir=str(tmp_path),
        ack=None,
        by=None,
        post=None,
        accepted=False,
    )
    assert cli.cmd_preflight(ns) == pf.EXIT_LOSS
    rid = json.loads((tmp_path / "latest.json").read_text())["report_id"]
    assert oct((tmp_path / f"report-{rid}.json").stat().st_mode & 0o777) == "0o400"
    # another scope: not accepted
    assert (
        cli.cmd_preflight(argparse.Namespace(**{**vars(ns), "ack": "0" * 16, "by": "ana"}))
        == cli.EXIT_REJECTED
    )
    # without its «before» (or with an empty one) the exact report is NOT accepted: nothing to compare later
    before = tmp_path / f"before-{rid}.json"
    kept = before.read_text()
    for text in (None, "{}"):
        before.unlink(missing_ok=True)
        if text is not None:
            before.write_text(text)
        assert (
            cli.cmd_preflight(argparse.Namespace(**{**vars(ns), "ack": rid, "by": "ana"}))
            == pf.EXIT_INCOMPLETE
        )
        assert not (tmp_path / f"ack-{rid}.json").exists()
    before.unlink(missing_ok=True)
    before.write_text(kept)
    # the exact report: accepted and recorded; no access granted
    assert cli.cmd_preflight(argparse.Namespace(**{**vars(ns), "ack": rid, "by": "ana"})) == 0
    ack = json.loads((tmp_path / f"ack-{rid}.json").read_text())
    assert ack["accepted_by"] == "ana" and ack["grants_access"] is False and ack["covers"]
    assert scratch.sql(SCRATCH, "SELECT count(*) AS n FROM ssh_host_key")[0]["n"] == 0
    # stale: the stored report is older than the window
    stale = json.loads((tmp_path / f"report-{rid}.json").read_text())
    stale["generated_at"] = int(time.time()) - cli.VALID_SECONDS - 5
    (tmp_path / f"report-{rid}.json").chmod(0o600)
    (tmp_path / f"report-{rid}.json").write_text(json.dumps(stale))
    assert (
        cli.cmd_preflight(argparse.Namespace(**{**vars(ns), "ack": rid, "by": "ana"}))
        == cli.EXIT_REJECTED
    )
    # the state changed after the report: the same id no longer matches
    (tmp_path / f"report-{rid}.json").write_text(
        json.dumps({**stale, "generated_at": int(time.time())})
    )
    scratch.sql(SCRATCH, "INSERT INTO ssh_host_key (node_id, port, fingerprint, state, source) SELECT id, 22, 'SHA256:y', 'trusted', 'approved' FROM node LIMIT 1")  # fmt: skip
    assert (
        cli.cmd_preflight(argparse.Namespace(**{**vars(ns), "ack": rid, "by": "ana"}))
        == cli.EXIT_REJECTED
    )


def test_atn04_as_the_only_loss_real_schema_recheck_exits_50(
    scratch: Db, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real Alembic 0046 -> head: the only loss is the trap of a node with its own unflagged profile."""
    import argparse

    upgrade("0046")
    seed(scratch)
    q = scratch.sql
    q(SCRATCH, "INSERT INTO ssh_host_key (node_id, port, fingerprint, state, source) SELECT id, 22, 'SHA256:' || id, 'trusted', 'approved' FROM node")  # fmt: skip
    q(SCRATCH, "INSERT INTO snmp_credential (name, version, secret_enc, use_for_traps) VALUES ('shared', 'v2c', '\\x00', true), ('own', 'v2c', '\\x00', false)")  # fmt: skip
    q(SCRATCH, "INSERT INTO app_setting (key, value) SELECT 'snmp.default_credential_id', to_jsonb(id) FROM snmp_credential WHERE name = 'shared'")  # fmt: skip
    q(SCRATCH, "UPDATE node SET snmp_credential_id = (SELECT id FROM snmp_credential WHERE name = 'own') WHERE mgmt_ip = '198.18.0.2'")  # fmt: skip
    base = argparse.Namespace(format="json", old_version="0.18.0", dir=str(tmp_path), ack=None, by=None, post=None, accepted=False)  # fmt: skip
    assert cli.cmd_preflight(base) == pf.EXIT_LOSS
    rid = json.loads((tmp_path / "latest.json").read_text())["report_id"]
    assert [f["purpose"] for f in json.loads((tmp_path / f"before-{rid}.json").read_text())["findings"]] == ["trap"]  # fmt: skip
    upgrade("heads")  # the update itself
    ref = str(tmp_path / f"before-{rid}.json")
    after = argparse.Namespace(**{**vars(base), "post": ref})
    assert cli.cmd_preflight(after) == pf.EXIT_APPLIED_WITH_LOSS  # --recheck: 50
    post = json.loads((tmp_path / f"post-{rid}.json").read_text())
    assert [(i["purpose"], i["target"]) for i in post["foreseen"]] == [
        ("trap", "trap v2c desde 198.18.0.2")
    ]
    assert post["unexpected"] == [] and post["coverage"]["trap"] == {"operative": 2, "total": 3}  # 2 of 3, not 2 of 2  # fmt: skip
    assert cli.cmd_preflight(argparse.Namespace(**{**vars(after), "accepted": True})) == pf.EXIT_COMPATIBLE  # fmt: skip


# ruff: noqa: E501, PT018


def _ns(tmp_path: Path, **extra: Any) -> Any:
    import argparse

    base = {
        "format": "json",
        "old_version": "0.18.0",
        "dir": str(tmp_path),
        "ack": None,
        "by": None,
        "post": None,
        "accepted": False,
    }
    return argparse.Namespace(**{**base, **extra})


def test_a_table_that_the_revision_requires_but_is_missing_is_an_incomplete_reading(
    scratch: Db, tmp_path: Path
) -> None:
    upgrade("0046")
    seed(scratch)
    scratch.sql(SCRATCH, "DROP TABLE ssh_host_key CASCADE")  # exists since 0028
    assert cli.cmd_preflight(_ns(tmp_path)) == pf.EXIT_INCOMPLETE
    assert not (tmp_path / "latest.json").exists()  # nothing that could be accepted later


def test_verify_current_passes_until_the_accesses_change(scratch: Db, tmp_path: Path) -> None:
    upgrade("0046")
    seed(scratch)
    assert cli.cmd_preflight(_ns(tmp_path)) == pf.EXIT_LOSS
    rid = json.loads((tmp_path / "latest.json").read_text())["report_id"]
    assert cli.cmd_preflight(_ns(tmp_path, verify_current=rid)) == 0
    # the operator changes an access while the update is being prepared
    scratch.sql(SCRATCH, "UPDATE node SET cli_method = 'telnet' WHERE mgmt_ip = '198.18.0.2'")
    assert cli.cmd_preflight(_ns(tmp_path, verify_current=rid)) == cli.EXIT_REJECTED


def test_the_first_acknowledgement_is_never_overwritten(scratch: Db, tmp_path: Path) -> None:
    upgrade("0046")
    seed(scratch)
    assert cli.cmd_preflight(_ns(tmp_path)) == pf.EXIT_LOSS
    rid = json.loads((tmp_path / "latest.json").read_text())["report_id"]
    assert cli.cmd_preflight(_ns(tmp_path, ack=rid, by="ana")) == 0
    first = (tmp_path / f"ack-{rid}.json").read_text()
    assert cli.cmd_preflight(_ns(tmp_path, ack=rid, by="otra-persona")) == 0
    assert (tmp_path / f"ack-{rid}.json").read_text() == first
    assert "otra-persona" not in first


def test_accepting_a_report_after_the_effective_profile_changed_is_refused(
    scratch: Db, tmp_path: Path
) -> None:
    """F-05: two profiles flagged for traps; moving a node from one to the other keeps the same rows
    and findings, but it is another sender: the earlier acceptance must not cover it."""
    upgrade("0046")
    seed(scratch, telnet=True)
    scratch.sql(
        SCRATCH,
        "INSERT INTO snmp_credential (name, version, secret_enc, use_for_traps) VALUES "
        "('p1', 'v2c', '\\x00', true), ('p2', 'v2c', '\\x00', true)",
    )
    ids = [r["id"] for r in scratch.sql(SCRATCH, "SELECT id FROM snmp_credential ORDER BY id")]
    scratch.sql(
        SCRATCH, "UPDATE node SET snmp_credential_id = $1 WHERE mgmt_ip = '198.18.0.1'", ids[0]
    )
    assert cli.cmd_preflight(_ns(tmp_path)) == pf.EXIT_LOSS
    rid = json.loads((tmp_path / "latest.json").read_text())["report_id"]
    scratch.sql(
        SCRATCH, "UPDATE node SET snmp_credential_id = $1 WHERE mgmt_ip = '198.18.0.1'", ids[1]
    )
    assert cli.cmd_preflight(_ns(tmp_path, ack=rid, by="ana")) == cli.EXIT_REJECTED
    assert not (tmp_path / f"ack-{rid}.json").exists()
    assert cli.cmd_preflight(_ns(tmp_path, verify_current=rid)) == cli.EXIT_REJECTED
