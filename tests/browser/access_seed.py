"""Prepare the paginated access-flow fixture in the disposable NOC database."""

import asyncio

from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node, Site


async def main() -> None:
    settings = Settings()
    assert settings.db_name.startswith("ztnms_noc_browser_")
    engine = create_engine(settings, pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            site = Site(name="QABULK fixture", nemonico="QABULK")
            db.add(site)
            await db.flush()
            db.add_all(
                [
                    Node(
                        site_id=site.id,
                        mgmt_ip=f"198.19.242.{index}",
                        display_name=f"Bulk lab {index:02d}" if index < 53 else "Outside filter",
                        role="otro",
                        status="identified",
                        cli_method="ssh",
                        cli_port=22,
                    )
                    for index in range(1, 54)
                ]
            )
            await db.commit()
    finally:
        await engine.dispose()


asyncio.run(main())
