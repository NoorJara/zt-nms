"""Server figures of the home panel come from /proc and the cgroup, with sane ranges."""

import asyncio

from ztnms.core.dashboard import server_info


def test_server_info_is_sane() -> None:
    info = asyncio.run(server_info(sample_s=0.05))
    assert info.cpus >= 1
    assert info.cpu_percent is None or 0 <= info.cpu_percent <= 100
    assert info.ram_percent is None or 0 < info.ram_percent <= 100
    assert info.disk_percent is None or 0 < info.disk_percent <= 100
    assert info.app_uptime_s >= 0
    assert info.scope in ("contenedor", "servidor")
