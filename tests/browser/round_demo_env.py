"""Inside the KEPT isolated environment: give the nodes of one demo run the lab profile, which a
discovery would give them (their synthetic addresses answer nothing). Isolated DB only.
usage: python /t/round_demo_env.py <run>"""

import asyncio
import json
import sys

from sqlalchemy import select

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node


async def main(run: str) -> None:
    settings = Settings()
    if settings.db_name != "ztnms_iso_corr":
        sys.exit(f"refusing to run on {settings.db_name!r}")
    engine = create_engine(settings, pool_size=2)
    async with create_session_factory(engine)() as db:
        stmt = select(Node).where(Node.display_name.like(f"%{run}%")).order_by(Node.id)
        nodes = list((await db.execute(stmt)).scalars())
        for node in nodes:
            node.profile_id = "huawei-vrp"
        await db.commit()
        print(json.dumps({"nodes": len(nodes)}))
    await engine.dispose()


asyncio.run(main(sys.argv[1]))
