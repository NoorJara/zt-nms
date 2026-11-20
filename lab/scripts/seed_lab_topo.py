#!/usr/bin/env python3
# ruff: noqa: E501, S603, RUF002
"""Prepare the DEV database and the files to import the interconnected lab from the web. LAB ONLY.

    uv run python lab/scripts/seed_lab_topo.py            # saved credentials + SSH fingerprints file

* creates (idempotent, by name) the SNMP credentials ``lab-huawei``, ``lab-ericsson``, ``lab-raisecom``
  and the CLI credential ``lab-cli`` that ``lab/import/lab-topologia.{xlsx,csv}`` name;
* copies the SSH host-key fingerprints of the simulated devices out of the running ``zt-lab-topo``
  container to ``lab/import/lab-topologia-huellas-ssh.csv`` (format of CLI › Identidad SSH › Importar;
  not versioned: the keys live in the container's volume).

The communities and the CLI password are LAB FIXTURES (lab/snmpsim/nodes.conf, lab/cli-sim/devices.conf)."""

import argparse
import asyncio
import shutil
import subprocess
from pathlib import Path

from sqlalchemy import select

from ztnms.core import inventory as inv
from ztnms.core.config import Settings
from ztnms.core.crypto import SecretBox
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import CliCredential, SnmpCredential
from ztnms.modules.cli.access import encrypt_secret

ROOT = Path(__file__).resolve().parents[2]
SNMP = {"lab-huawei": "zt-huawei", "lab-ericsson": "zt-ericsson", "lab-raisecom": "zt-raisecom"}
CLI = ("lab-cli", "ztlab", "zt-lab-cli-pass")


async def seed() -> None:
    settings = Settings()
    engine = create_engine(settings, pool_size=1)
    box = SecretBox(settings.secret_key)
    try:
        async with create_session_factory(engine)() as db:
            for name, community in SNMP.items():
                existing = (
                    await db.execute(select(SnmpCredential).where(SnmpCredential.name == name))
                ).scalar_one_or_none()
                if existing is not None:
                    continue
                await inv.save_credential(
                    db,
                    box,
                    credential=None,
                    name=name,
                    version=inv.SnmpVersion.V2C,
                    community=community,
                )
            name, user, password = CLI
            cli = (
                await db.execute(select(CliCredential).where(CliCredential.name == name))
            ).scalar_one_or_none()
            if cli is None:
                db.add(
                    CliCredential(
                        name=name, username=user, secret_enc=encrypt_secret(box, password, None)
                    )
                )
            await db.commit()
    finally:
        await engine.dispose()
    print("credentials ready:", ", ".join([*SNMP, CLI[0]]))


def hostkeys() -> None:
    docker = shutil.which("docker") or "docker"
    target = ROOT / "lab" / "import" / "lab-topologia-huellas-ssh.csv"
    done = subprocess.run(
        [docker, "cp", "zt-lab-topo:/keys/hostkeys.csv", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise SystemExit(
            f"zt-lab-topo is not running ({done.stderr.strip()}): start it with the lab"
        )
    print(f"fingerprints written to {target.relative_to(ROOT)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials-only", action="store_true")
    args = parser.parse_args()
    if args.credentials_only and Settings().db_name != "operator_demo":
        parser.error("--credentials-only requires the operator_demo database")
    asyncio.run(seed())
    if not args.credentials_only:
        hostkeys()
