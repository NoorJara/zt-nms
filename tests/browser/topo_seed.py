# ruff: noqa: E501, S607
"""Seeds / removes what the interconnected-lab browser check needs: an admin, the saved credentials the import
file names (lab-huawei, lab-ericsson, lab-raisecom, lab-cli), the SSH fingerprints file of the simulated devices
and a clean state (no lab nodes or TXL sites, every link up). LAB ONLY (172.31.10.110-117).
usage: topo_seed.py setup | teardown      (setup prints "user password")"""

import runpy
import subprocess
import sys
from pathlib import Path

from sqlalchemy import delete, func, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import ImportJob, ImportUpload, Node, NodeCandidate, Site
from ztnms.core.roles import UserRole

settings = Settings()
ROOT = Path(__file__).resolve().parents[2]
IPS = [f"172.31.10.{n}" for n in range(110, 118)]


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(Node).where(func.host(Node.mgmt_ip).in_(IPS)))
            await db.execute(delete(Site).where(Site.nemonico.like("TXL%")))
            await db.execute(delete(NodeCandidate).where(func.host(NodeCandidate.mgmt_ip).in_(IPS)))
            await db.execute(delete(ImportUpload))
            await db.execute(
                delete(ImportJob).where(ImportJob.status.in_(["done", "failed", "cancelled"]))
            )
            await db.commit()
        async with create_session_factory(engine)() as db:
            left = (
                await db.execute(
                    select(func.count()).select_from(Node).where(func.host(Node.mgmt_ip).in_(IPS))
                )
            ).scalar_one()
            assert left == 0
    finally:
        await engine.dispose()


def links_up() -> None:
    subprocess.run(
        ["docker", "exec", "zt-lab-topo", "sh", "-c", "echo '{}' > /state/links.json"], check=False
    )


if sys.argv[1] == "setup":
    run(wipe())
    links_up()
    mod = runpy.run_path(
        str(ROOT / "lab" / "scripts" / "seed_lab_topo.py"), run_name="seed_lab_topo_as_lib"
    )
    run(mod["seed"]())
    mod["hostkeys"]()
    print(make_user(settings, UserRole.ADMIN, tag="topobrowser"), PASSWORD)
else:
    run(wipe())
    links_up()
    cleanup(settings)
