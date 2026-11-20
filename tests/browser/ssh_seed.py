# ruff: noqa: E501, S603, S607
"""Seeds / removes what the SSH trust-on-first-use browser check needs: an admin, the lab's saved SNMP credentials, an
import file of the interconnected lab WITHOUT a CLI credential (the check creates and assigns it from the web), the
fingerprints the lab devices really have (to compare with what the screens show) and a clean state. LAB ONLY.
usage: ssh_seed.py setup <out_dir> | teardown      (setup prints "user password")"""

import csv
import io
import runpy
import subprocess
import sys
from pathlib import Path

import asyncssh
import openpyxl
from sqlalchemy import delete, func, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core import cli_credentials as pool
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import (
    CliCredential,
    ImportJob,
    ImportUpload,
    Node,
    NodeCandidate,
    Site,
    SnmpCredential,
    SshHostKey,
)
from ztnms.core.roles import UserRole

settings = Settings()
ROOT = Path(__file__).resolve().parents[2]
IPS = [f"172.31.10.{n}" for n in range(110, 118)]
CREDS = ("lab-topo-cli", "lab-topo-hw")


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            ids = [
                i
                for (i,) in (
                    await db.execute(select(Node.id).where(func.host(Node.mgmt_ip).in_(IPS)))
                ).all()
            ]
            for nid in ids:
                await pool.set_chain(db, "node", nid, [])
                await db.execute(delete(SshHostKey).where(SshHostKey.node_id == nid))
            await db.execute(delete(Node).where(Node.id.in_(ids or [0])))
            await db.execute(delete(Site).where(Site.nemonico.like("TXL%")))
            await db.execute(delete(NodeCandidate).where(func.host(NodeCandidate.mgmt_ip).in_(IPS)))
            await db.execute(delete(ImportUpload))
            await db.execute(
                delete(ImportJob).where(ImportJob.status.in_(["done", "failed", "cancelled"]))
            )
            await db.execute(delete(CliCredential).where(CliCredential.name == CREDS[0]))
            await db.execute(delete(SnmpCredential).where(SnmpCredential.name == CREDS[1]))
            await db.commit()
    finally:
        await engine.dispose()


def lab(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=False
    ).stdout.strip()


def require_isolated() -> None:
    assert settings.db_name.startswith("ztnms_noc_browser_")


async def prior_key(out: Path) -> None:
    """Simulate an earlier trust record without changing any key in the shared lab."""
    require_isolated()
    ip = "172.31.10.111"
    key = asyncssh.generate_private_key("ssh-ed25519")
    fingerprint = key.get_fingerprint("sha256")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            row = (
                await db.execute(
                    select(SshHostKey)
                    .join(Node)
                    .where(
                        func.host(Node.mgmt_ip) == ip,
                        SshHostKey.state == "trusted",
                        SshHostKey.port == 22,
                    )
                )
            ).scalar_one()
            row.fingerprint = fingerprint
            row.public_key = key.export_public_key().decode("ascii").strip()
            await db.commit()
    finally:
        await engine.dispose()
    fixture = out / "fingerprints.csv"
    with fixture.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        headers = reader.fieldnames
    assert headers
    for row_data in rows:
        if row_data["ip_gestion"] == ip:
            row_data["huella_sha256"] = fingerprint
    with fixture.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


if sys.argv[1] == "prior-key":
    run(prior_key(Path(sys.argv[2])))
elif sys.argv[1] in {"setup", "setup-isolated"}:
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "setup-isolated":
        require_isolated()
    else:
        run(wipe())
        lab("exec", "zt-lab-topo", "sh", "-c", "echo '{}' > /state/links.json")
    mod = runpy.run_path(
        str(ROOT / "lab" / "scripts" / "seed_lab_topo.py"), run_name="seed_lab_topo_as_lib"
    )
    run(mod["seed"]())
    # the lab import file with NO CLI credential (the SSH protocol stays): it is created and assigned in the web
    rows = list(
        csv.reader(
            io.StringIO((ROOT / "lab" / "import" / "lab-topologia.csv").read_text(encoding="utf-8"))
        )
    )
    head = rows[0]
    col = head.index("credencial_cli_primaria")
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(head)
    for r in rows[1:]:
        r[col] = ""
        ws.append(r)
    wb.save(out / "lab-sin-credencial-cli.xlsx")
    (out / "fingerprints.csv").write_text(
        lab("exec", "zt-lab-topo", "cat", "/keys/hostkeys.csv") + "\n", encoding="utf-8"
    )
    print(make_user(settings, UserRole.ADMIN, tag="sshbrowser"), PASSWORD)
else:
    run(wipe())
    lab("exec", "zt-lab-topo", "sh", "-c", "echo '{}' > /state/links.json")
    cleanup(settings)
