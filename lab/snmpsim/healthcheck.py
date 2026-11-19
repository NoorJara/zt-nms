"""Container healthcheck: every node in nodes.conf answers GET sysObjectID.0 with its community.

snmpsim binds its sockets before it is able to answer (the first requests can take ~20 s), so a
socket check is not enough.
"""

import asyncio
import os
import sys
from pathlib import Path

from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    get_cmd,
)

SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"


def nodes(conf: Path) -> list[tuple[str, str]]:
    out = []
    for line in conf.read_text().splitlines():
        parts = line.split()
        if parts and not parts[0].startswith("#"):
            out.append((parts[0], parts[1]))
    return out


async def check(engine: SnmpEngine, ip: str, community: str) -> bool:
    target = await UdpTransportTarget.create((ip, 161), timeout=2, retries=0)
    err_ind, err_status, _, _ = await get_cmd(
        engine,
        CommunityData(community, mpModel=1),
        target,
        ContextData(),
        ObjectType(ObjectIdentity(SYS_OBJECT_ID)),
    )
    return not err_ind and not err_status


async def main() -> int:
    engine = SnmpEngine()
    try:
        results = [
            await check(engine, ip, c)
            for ip, c in nodes(Path(os.environ.get("NODES_CONF", "/etc/zt-lab/nodes.conf")))
        ]
    finally:
        engine.close_dispatcher()
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
