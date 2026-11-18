"""Between the two phases of the browser check, somebody else changes a value that the preview
of the combined file was going to change (the role of 198.18.243.3): confirming must
report a conflict.
usage: python -m tests.browser.update_stale"""

import asyncio

from sqlalchemy import select

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node


async def main() -> None:
    engine = create_engine(Settings(), pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            node = (
                await db.execute(select(Node).where(Node.mgmt_ip == "198.18.243.3"))
            ).scalar_one()
            node.role = "transporte"
            await db.commit()
    finally:
        await engine.dispose()


asyncio.run(main())
print("role of 198.18.243.3 changed by somebody else")
