"""Seeds / removes the synthetic data of the browser checks and an admin: 40 nodes in POP TXB01
(198.18.248.x), 130 empty POPs TXQ001-TXQ120 and TXQ990-TXQ999 and 2 nodes in TXQ999 (198.18.246.x).
usage: seed.py setup | teardown   (prints "user password site_id")"""

import sys

from sqlalchemy import delete, select

from tests.integration.webtools import PASSWORD, cleanup, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site
from ztnms.core.roles import UserRole

settings = Settings()


async def wipe() -> None:
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            sites = select(Site.id).where((Site.nemonico == "TXB01") | Site.nemonico.like("TXQ%"))
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(
                delete(Site).where((Site.nemonico == "TXB01") | Site.nemonico.like("TXQ%"))
            )
            await db.commit()
    finally:
        await engine.dispose()


async def seed() -> int:
    await wipe()
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="browser", nemonico="TXB01")
            db.add(site)
            await db.flush()
            for i in range(1, 41):
                db.add(Node(mgmt_ip=f"198.18.248.{i}", role="otro", site_id=site.id))
            codes = [f"TXQ{i:03d}" for i in range(1, 121)] + [f"TXQ99{i}" for i in range(10)]
            qsites = {c: Site(name=f"browser {c}", nemonico=c) for c in codes}
            db.add_all(qsites.values())
            await db.flush()
            for i in (1, 2):
                db.add(Node(mgmt_ip=f"198.18.246.{i}", role="otro", site_id=qsites["TXQ999"].id))
            await db.commit()
            return site.id
    finally:
        await engine.dispose()


if sys.argv[1] == "setup":
    user = make_user(settings, UserRole.ADMIN, tag="browser")
    print(user, PASSWORD, run(seed()))
else:
    run(wipe())
    cleanup(settings)
