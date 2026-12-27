"""Read-only picture of an installation's database for the pre-update check.

One ``READ ONLY`` transaction, plain ``SELECT``s, no Alembic and no application code of the new
version run against the old schema. Columns and tables a given revision does not have are simply
absent from the snapshot (the adapters tolerate older schemas); a schema that cannot be understood
is reported as a limit of the analysis and never guessed. Only non-secret columns are copied.
"""

from __future__ import annotations

import json
from typing import Any

import asyncpg

from ztnms.core.preflight import Snapshot, revision_number

NODE_COLUMNS = (
    "id",
    "origin",
    "site_id",
    "mgmt_ip",
    "sys_name",
    "display_name",
    "role",
    "snmp_credential_id",
    "cli_method",
    "cli_port",
    "console_server_id",
    "console_port",
    "console_credential_id",
)
SITE_COLUMNS = ("id", "snmp_credential_id", "cli_method", "cli_port")
SETTING_KEYS = (
    "cli.default_method",
    "cli.default_port_ssh",
    "cli.default_port_telnet",
    "snmp.default_credential_id",
    "ssh.hostkey_report_until",
    "ssh.hostkey_report_max_node",
)
NEEDED = ("node", "alembic_version")
# First migration that creates each table the analysis reads: from that revision on it MUST exist.
# A table that is missing in a database that should have it is an incomplete reading, not «no data».
TABLE_SINCE = {
    "app_setting": 2,
    "site": 3,
    "snmp_credential": 3,
    "policy": 9,
    "cli_credential_link": 11,
    "ssh_host_key": 28,
    "console_server": 39,
    "node_cli_reach": 46,
    "node_cli_consent": 47,
}


def _pick(row: asyncpg.Record, columns: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for c in columns:
        if c in row:
            value = row[c]
            out[c] = str(value) if c == "mgmt_ip" and value is not None else value
    return out


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


async def read_snapshot(conn: asyncpg.Connection, *, version: str | None) -> Snapshot:
    """Everything the analysis needs, from ``conn`` (a connection to the previous database)."""
    snap = Snapshot(version=version)
    async with conn.transaction(readonly=True, isolation="repeatable_read"):
        names = await conn.fetch(
            "select table_name from information_schema.tables where table_schema = 'public'"
        )
        snap.tables = {r["table_name"] for r in names}
        for needed in NEEDED:
            if needed not in snap.tables:
                snap.problems.append(f"la base no tiene la tabla «{needed}»: no parece de zt-nms")
        if snap.problems:
            return snap
        snap.revisions = [
            r["version_num"] for r in await conn.fetch("select version_num from alembic_version")
        ]
        current = revision_number(snap.revisions)
        if current is None:
            snap.problems.append("no se pudo determinar la revisión de la base: lectura incompleta")
            return snap
        for table, since in TABLE_SINCE.items():
            if current >= since and table not in snap.tables:
                snap.problems.append(
                    f"la base está en la revisión {current} pero falta la tabla «{table}» "
                    f"(existe desde la {since}): lectura incompleta"
                )
        if snap.problems:
            return snap
        snap.nodes = [
            _pick(r, NODE_COLUMNS) for r in await conn.fetch("select * from node order by id")
        ]
        if "site" in snap.tables:
            snap.sites = {
                r["id"]: _pick(r, SITE_COLUMNS) for r in await conn.fetch("select * from site")
            }
        if "app_setting" in snap.tables:
            for r in await conn.fetch(
                "select key, value from app_setting where key = any($1)", list(SETTING_KEYS)
            ):
                snap.settings[r["key"]] = _json(r["value"])
        until = snap.settings.get("ssh.hostkey_report_until")
        top = snap.settings.get("ssh.hostkey_report_max_node")
        snap.ssh_transition_until = str(until) if until else None
        snap.ssh_transition_max_node = int(str(top)) if str(top).lstrip("-").isdigit() else None
        if "cli_credential_link" in snap.tables:
            snap.cli_links = [
                {k: r[k] for k in ("id", "scope", "scope_id", "credential_id", "position")}
                for r in await conn.fetch("select * from cli_credential_link")
            ]
        if "ssh_host_key" in snap.tables:
            # from 0053 a key says its destination; earlier ones are inferred as that migration will
            has_scope = current is not None and current >= 53
            columns = "node_id, port, state, fingerprint" + (", scope" if has_scope else "")
            snap.host_keys = [
                {
                    **{k: r[k] for k in ("node_id", "port", "state", "fingerprint")},
                    **({"scope": r["scope"]} if has_scope else {}),
                }
                for r in await conn.fetch(f"select {columns} from ssh_host_key")  # noqa: S608
            ]
        if "node_cli_consent" in snap.tables:
            snap.consents = [
                {
                    "node_id": r["node_id"],
                    "kind": r["kind"],
                    "binding": _json(r["binding"]),
                    "username": r["username"],
                }
                for r in await conn.fetch(
                    "select node_id, kind, binding, username from node_cli_consent"
                )
            ]
        if "console_server" in snap.tables:
            snap.console_servers = {
                r["id"]: {k: r[k] for k in ("id", "name", "host", "method")}
                for r in await conn.fetch("select id, name, host, method from console_server")
            }
        if "snmp_credential" in snap.tables:
            cols = await conn.fetch(
                "select column_name from information_schema.columns "
                "where table_name = 'snmp_credential'"
            )
            have = {c["column_name"] for c in cols}
            wanted = [c for c in ("id", "version", "use_for_traps") if c in have]
            rows = await conn.fetch(f"select {', '.join(wanted)} from snmp_credential")  # noqa: S608 - fixed names
            snap.snmp_profiles = {r["id"]: dict(r) for r in rows}
        if "policy" in snap.tables:
            for r in await conn.fetch("select role, settings from policy where scope = 'role'"):
                settings = _json(r["settings"]) or {}
                if isinstance(settings, dict) and r["role"]:
                    snap.role_profiles[r["role"]] = settings.get("snmp_credential_id")
        if "node_cli_reach" in snap.tables:
            snap.cli_reach = {
                r["node_id"]: {"state": r["state"]}
                for r in await conn.fetch("select node_id, state from node_cli_reach")
            }
    return snap
