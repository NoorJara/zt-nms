#!/usr/bin/env python3
"""Trap generator for the zt-nms laboratory (LAB ONLY).

Builds SNMP v1/v2c traps and informs with pysnmp's low-level protocol modules and sends them over
UDP. It only ever sends to 127.0.0.0/8 or the zt-lab networks (it refuses anything else), never
reads from the network and never uses snmpset.

    trapgen.py --target 127.0.0.1:1162 --community zt-trap-lab linkDown --ifindex 3
    trapgen.py --target 127.0.0.1:1162 burst --count 1000 --seconds 10
    trapgen.py --target 127.0.0.1:1162 --community wrong linkDown   # negative case

The library functions (``build_v2c`` ...) are used by the tests too."""

from __future__ import annotations

import argparse
import ipaddress
import random
import socket
import sys
import time

from pyasn1.codec.ber import encoder
from pysnmp.proto import api
from pysnmp.proto.api import v1 as v1mod
from pysnmp.proto.api import v2c as pmod

SYS_UPTIME_0 = "1.3.6.1.2.1.1.3.0"
SNMP_TRAP_OID_0 = "1.3.6.1.6.3.1.1.4.1.0"
STD_TRAPS = {
    "coldStart": "1.3.6.1.6.3.1.1.5.1",
    "warmStart": "1.3.6.1.6.3.1.1.5.2",
    "linkDown": "1.3.6.1.6.3.1.1.5.3",
    "linkUp": "1.3.6.1.6.3.1.1.5.4",
    "authenticationFailure": "1.3.6.1.6.3.1.1.5.5",
}
IF_INDEX = "1.3.6.1.2.1.2.2.1.1"
IF_ADMIN = "1.3.6.1.2.1.2.2.1.7"
IF_OPER = "1.3.6.1.2.1.2.2.1.8"
ALLOWED_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("172.31.0.0/16"),  # zt-lab-sim
    ipaddress.ip_network("172.30.0.0/16"),  # zt-nms / lab bridges
)


def check_target(host: str) -> str:
    """Refuse anything that is not the laboratory (laboratory-only network rule)."""
    ip = ipaddress.ip_address(socket.gethostbyname(host))
    if not any(ip in net for net in ALLOWED_NETS):
        raise SystemExit(f"refused: {ip} is not a laboratory address")
    return str(ip)


def _varbinds(
    trap_oid: str, uptime: int, extra: list[tuple[str, object]]
) -> list[tuple[str, object]]:
    return [
        (SYS_UPTIME_0, pmod.TimeTicks(uptime)),
        (SNMP_TRAP_OID_0, pmod.ObjectIdentifier(trap_oid)),
        *extra,
    ]


def link_varbinds(ifindex: int, *, up: bool) -> list[tuple[str, object]]:
    state = 1 if up else 2
    return [
        (f"{IF_INDEX}.{ifindex}", pmod.Integer(ifindex)),
        (f"{IF_ADMIN}.{ifindex}", pmod.Integer(1)),
        (f"{IF_OPER}.{ifindex}", pmod.Integer(state)),
    ]


def build_v2c(
    community: str,
    trap_oid: str,
    extra: list[tuple[str, object]] | None = None,
    *,
    uptime: int = 123456,
    request_id: int | None = None,
    inform: bool = False,
) -> bytes:
    """A v2c trap (or inform) as bytes."""
    pdu = pmod.InformRequestPDU() if inform else pmod.TrapPDU()
    pmod.apiTrapPDU.set_defaults(pdu)
    pmod.apiTrapPDU.set_varbinds(pdu, _varbinds(trap_oid, uptime, extra or []))
    pmod.apiTrapPDU.set_request_id(
        pdu,
        request_id if request_id is not None else random.randint(1, 2**30),  # noqa: S311 - a request id, not a secret
    )
    msg = pmod.Message()
    pmod.apiMessage.set_defaults(msg)
    pmod.apiMessage.set_community(msg, community)
    pmod.apiMessage.set_pdu(msg, pdu)
    return encoder.encode(msg)


def build_v1(community: str, *, enterprise: str = "1.3.6.1.4.1.99999", generic: int = 2) -> bytes:
    """A v1 trap (the receiver of M7 only counts these as unsupported)."""
    pdu = v1mod.TrapPDU()
    v1mod.apiTrapPDU.set_defaults(pdu)
    v1mod.apiTrapPDU.set_enterprise(pdu, enterprise)
    v1mod.apiTrapPDU.set_generic_trap(pdu, generic)
    msg = v1mod.Message()
    v1mod.apiMessage.set_defaults(msg)
    v1mod.apiMessage.set_community(msg, community)
    v1mod.apiMessage.set_pdu(msg, pdu)
    return encoder.encode(msg)


def send(target: tuple[str, int], payloads: list[bytes], *, per_second: float | None = None) -> int:
    host = check_target(target[0])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sent = 0
    start = time.monotonic()
    try:
        for i, data in enumerate(payloads):
            sock.sendto(data, (host, target[1]))
            sent += 1
            if per_second:
                delay = start + (i + 1) / per_second - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
    finally:
        sock.close()
    return sent


def decode_version(data: bytes) -> int:
    return int(api.decodeMessageVersion(data))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--target", default="127.0.0.1:1162")
    ap.add_argument("--community", default="zt-trap-lab")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("linkDown", "linkUp"):
        p = sub.add_parser(name)
        p.add_argument("--ifindex", type=int, default=1)
    sub.add_parser("coldStart")
    b = sub.add_parser("burst")
    b.add_argument("--count", type=int, default=1000)
    b.add_argument("--seconds", type=float, default=10.0)
    b.add_argument(
        "--distinct", type=int, default=0, help="distinct interfaces (0 = all different)"
    )
    args = ap.parse_args(argv)
    host, _, port = args.target.partition(":")
    target = (host, int(port or 1162))
    if args.cmd in ("linkDown", "linkUp"):
        up = args.cmd == "linkUp"
        data = build_v2c(args.community, STD_TRAPS[args.cmd], link_varbinds(args.ifindex, up=up))
        print(f"sent {send(target, [data])} {args.cmd}")
    elif args.cmd == "coldStart":
        print(f"sent {send(target, [build_v2c(args.community, STD_TRAPS['coldStart'])])} coldStart")
    else:
        n = args.count
        distinct = args.distinct or n
        payloads = [
            build_v2c(
                args.community, STD_TRAPS["linkDown"], link_varbinds(1 + i % distinct, up=False)
            )
            for i in range(n)
        ]
        print(f"sent {send(target, payloads, per_second=n / args.seconds)} burst traps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
