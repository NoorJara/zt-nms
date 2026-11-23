#!/usr/bin/env python3
"""Synthetic M17 traps. Only numeric IPv4 loopback addresses are permitted."""

from __future__ import annotations

import argparse
import ipaddress
import os
import time

from lab.traps.trapgen import build_v2c, pmod, send

PREFIX = "1.3.6.1.4.1.32473.17"
NOTIFICATIONS = {"guard": 1, "storm": 2, "mac_flap": 3, "recovery": 4, "unknown": 99}
STP = "1.3.6.1.2.1.17.0.2"


def packet(
    kind: str,
    community: str,
    *,
    port: int = 3,
    vlan: int = 42,
    mac: str | None = "02:00:00:00:00:01",
) -> bytes:
    if kind == "stp":
        return build_v2c(community, STP)
    fields = [
        (f"{PREFIX}.1.1.0", pmod.Integer(port)),
        (f"{PREFIX}.1.3.0", pmod.Integer(vlan)),
    ]
    if kind == "mac_flap":
        fields.append((f"{PREFIX}.1.2.0", pmod.Integer(port + 1)))
        if mac is not None:
            fields.append((f"{PREFIX}.1.4.0", pmod.OctetString(mac)))
    return build_v2c(community, f"{PREFIX}.0.{NOTIFICATIONS[kind]}", fields)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument(
        "scenario", choices=("isolated", "correlated", "recovery", "flood", "unknown", "partial")
    )
    args = parser.parse_args()
    ip = ipaddress.IPv4Address(args.target)
    if not ip.is_loopback or not 1 <= args.port <= 65535:
        parser.error("solo se permite IPv4 loopback y un puerto UDP válido")
    community = os.getenv("ZT_LOOP_FIXTURE_COMMUNITY", "zt-trap-lab")
    steps = {
        "isolated": ["stp"], "correlated": ["mac_flap", "storm", "storm"],
        "recovery": ["recovery"], "unknown": ["unknown"],
    }  # fmt: skip
    if args.scenario == "flood":
        payloads = [packet("storm", community, port=i + 1) for i in range(300)]
        send((str(ip), args.port), payloads, per_second=200)
        return
    if args.scenario == "partial":
        send((str(ip), args.port), [packet("mac_flap", community, mac=None)])
        return
    for kind in steps[args.scenario]:
        send((str(ip), args.port), [packet(kind, community)])
        time.sleep(0.1)


if __name__ == "__main__":
    main()
