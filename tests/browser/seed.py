"""Seeds / removes the synthetic nodes (198.18.248.x, POP TXB01) and an admin for the browser check.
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
            sites = select(Site.id).where(Site.nemonico == "TXB01")
            await db.execute(delete(Node).where(Node.site_id.in_(sites)))
            await db.execute(delete(Site).where(Site.nemonico == "TXB01"))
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
