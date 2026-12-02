"""One ICMP echo without privileges (a datagram ICMP socket, as ``ping`` does when it is not root).

Needs ``net.ipv4.ping_group_range`` to include the process' group (containers allow it by default).
Where the socket cannot be made, the result says so: it is never reported as «no answer»."""

from __future__ import annotations

import asyncio
import os
import socket
import struct
import time
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Echo:
    outcome: str  # ok | timeout | unavailable
    ms: float = 0.0
    detail: str = ""


def _checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return int(~total & 0xFFFF)


def _ping(host: str, wait_s: float) -> Echo:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP)
    except OSError as exc:
        return Echo("unavailable", detail=f"no se puede abrir un socket ICMP ({exc.strerror})")
    ident, seq = os.getpid() & 0xFFFF, 1
    with sock:
        sock.settimeout(wait_s)
        body = struct.pack("!BBHHH", 8, 0, 0, ident, seq) + b"zt-nms"
        packet = struct.pack("!BBHHH", 8, 0, _checksum(body), ident, seq) + b"zt-nms"
        started = time.monotonic()
        try:
            sock.sendto(packet, (host, 0))
            deadline = started + wait_s
            while True:
                sock.settimeout(max(0.05, deadline - time.monotonic()))
                data, _ = sock.recvfrom(1024)
                if len(data) >= 8 and data[0] == 0:  # echo reply
                    return Echo("ok", round((time.monotonic() - started) * 1000, 1))
        except TimeoutError:
            return Echo("timeout")
        except OSError as exc:
            return Echo("timeout", detail=exc.strerror or "")


async def ping(host: str, wait_s: float = 2.0) -> Echo:
    return await asyncio.to_thread(_ping, host, wait_s)
