#!/usr/bin/env python3
"""Write lab/recordings/synthetic/huawei-atn-sim.snmprec: a SYNTHETIC Huawei access router (written
for zt-nms, no real data) that exposes every catalog category the M4 discovery reads: interfaces
(physical, sub-interface, trunk, loopback), ENTITY-MIB, Huawei CPU/memory/temperature and optics
with thresholds, LLDP neighbours, BGP and OSPF neighbours, LDP sessions, a TE tunnel, pseudowires
and a VRF. Addresses come from 198.18.0.0/15 (RFC 2544). Python standard library only.

    python3 lab/scripts/gen_huawei_atn_sim.py [--variant rediscovery] > file.snmprec

``--variant rediscovery`` writes the same device after a change: GigabitEthernet0/2/3 removed,
GigabitEthernet0/2/5 added and the trunk renumbered (ifIndex 8 -> 18). Tests use it offline.
"""

from __future__ import annotations

import argparse
import sys

SYS = "1.3.6.1.2.1.1"
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
ENT = "1.3.6.1.2.1.47.1.1.1.1"
HW_STATE = "1.3.6.1.4.1.2011.5.25.31.1.1.1.1"
HW_OPT = "1.3.6.1.4.1.2011.5.25.31.1.1.3.1"
LLDP_LOC = "1.0.8802.1.1.2.1.3.7.1"
LLDP_REM = "1.0.8802.1.1.2.1.4.1.1"
BGP = "1.3.6.1.2.1.15.3.1"
OSPF = "1.3.6.1.2.1.14.10.1"
LDP = "1.3.6.1.2.1.10.166.4.1.3.3.1"
TE = "1.3.6.1.2.1.10.166.3.2.2.1"
PW = "1.3.6.1.2.1.10.246.1.2.1"
VRF = "1.3.6.1.2.1.10.166.11.1.2.2.1"

# ifIndex, name, type, oper, speed Mbps, alias, entity index (ports only)
IFACES = [
    (1, "NULL0", 1, 1, 0, "", None),
    (2, "LoopBack0", 24, 1, 0, "router-id", None),
    (3, "GigabitEthernet0/2/0", 6, 1, 1000, "uplink a agregacion 1", 16908300),
    (4, "GigabitEthernet0/2/1", 6, 1, 1000, "uplink a agregacion 2", 16908301),
    (5, "GigabitEthernet0/2/2", 6, 1, 1000, "cliente fibra", 16908302),
    (6, "GigabitEthernet0/2/3", 6, 2, 1000, "libre", 16908303),
    (7, "GigabitEthernet0/2/1.100", 135, 1, 1000, "servicio L2VPN 100", None),
    (8, "Eth-Trunk1", 161, 1, 2000, "trunk a agregacion", None),
]


def ipx(ip: str) -> str:
    return "".join(f"{int(o):02x}" for o in ip.split("."))


def build(variant: str | None) -> list[str]:
    ifaces = list(IFACES)
    if variant == "rediscovery":
        ifaces = [i for i in ifaces if i[1] != "GigabitEthernet0/2/3"]
        ifaces = [(18, *i[1:]) if i[1] == "Eth-Trunk1" else i for i in ifaces]
        ifaces.append((9, "GigabitEthernet0/2/5", 6, 1, 1000, "cliente nuevo", 16908305))
    rows: list[tuple[str, str, str]] = [
        (
            f"{SYS}.1.0",
            "4",
            "Huawei Versatile Routing Platform Software\r\n"
            "VRP (R) software, Version 8.180 (ATN 910C-B V300R005C10SPC200)\r\n"
            "Copyright (C) 2000-2026 HUAWEI TECH Co., Ltd.\r\nHUAWEI ATN 910C-B",
        ),
        (f"{SYS}.2.0", "6", "1.3.6.1.4.1.2011.2.999.1"),
        (f"{SYS}.3.0", "67:numeric", "rate=100,initial=12960000"),
        (f"{SYS}.4.0", "4", "zt-nms lab (synthetic device)"),
        (f"{SYS}.5.0", "4", "zt-atn-sim"),
        (f"{SYS}.6.0", "4", "location-lab"),
    ]
    for idx, name, iftype, oper, speed, alias, _ent in ifaces:
        traffic = oper == 1 and iftype in (6, 135, 161)
        rows += [
            (f"{IF}.1.{idx}", "2", str(idx)),
            (f"{IF}.2.{idx}", "4", name),
            (f"{IF}.3.{idx}", "2", str(iftype)),
            (f"{IF}.4.{idx}", "2", "1500"),
            (f"{IF}.5.{idx}", "66", str(min(speed * 1_000_000, 4294967295))),
            (f"{IF}.7.{idx}", "2", "1"),
            (f"{IF}.8.{idx}", "2", str(oper)),
            (f"{IF}.10.{idx}", "65", "123456" if traffic else "0"),
            (f"{IF}.13.{idx}", "65", "0"),
            (f"{IF}.14.{idx}", "65", "2" if traffic else "0"),
            (f"{IF}.16.{idx}", "65", "654321" if traffic else "0"),
            (f"{IF}.19.{idx}", "65", "0"),
            (f"{IF}.20.{idx}", "65", "0"),
            (f"{IFX}.1.{idx}", "4", name),
            (
                f"{IFX}.6.{idx}",
                "70:numeric",
                f"rate={1000 * idx},initial={10**9 * idx}" if traffic else "rate=0,initial=0",
            ),
            (
                f"{IFX}.10.{idx}",
                "70:numeric",
                f"rate={800 * idx},initial={10**9 * idx}" if traffic else "rate=0,initial=0",
            ),
            (f"{IFX}.15.{idx}", "66", str(speed)),
            (f"{IFX}.18.{idx}", "4", alias),
        ]
    entities = [(16842753, "ATN 910C-B", 3), (16908289, "CXP 2", 9)]
    entities += [(ent, name, 10) for _i, name, _t, _o, _s, _a, ent in ifaces if ent]
    for ent, name, cls in sorted(entities):
        rows += [
            (f"{ENT}.2.{ent}", "4", name),
            (f"{ENT}.5.{ent}", "2", str(cls)),
            (f"{ENT}.7.{ent}", "4", name),
            (f"{ENT}.11.{ent}", "4", f"SN-SIM-{ent}" if cls != 10 else ""),
            (f"{ENT}.13.{ent}", "4", "ATN910C-B" if cls == 3 else ""),
        ]
    for ent, _n, _c in sorted(entities):
        board = ent == 16908289
        rows += [
            (f"{HW_STATE}.5.{ent}", "2", "23" if board else "0"),
            (f"{HW_STATE}.7.{ent}", "2", "41" if board else "0"),
            (f"{HW_STATE}.11.{ent}", "2", "45" if board else "0"),
        ]
    optic_ports = sorted(i[6] for i in ifaces if i[6])
    for n, ent in enumerate(optic_ports):
        absent = ent == 16908303
        rx, tx = (-1, -1) if absent else (-520 - 40 * n, 210 - 10 * n)
        values = {
            5: 2147483647 if absent else 38,
            7: 2147483647 if absent else 6200,
            8: rx,
            9: tx,
            13: -2300,
            14: 50,
            15: -900,
            16: 500,
            20: -2000,
            21: 0,
            22: -800,
            23: 400,
        }
        rows += [(f"{HW_OPT}.{c}.{ent}", "2", str(v)) for c, v in values.items()]
        rows += [
            (f"{HW_OPT}.24.{ent}", "4", "" if absent else "HUAWEI"),
            (f"{HW_OPT}.25.{ent}", "4", "" if absent else "34060286"),
        ]
    lldp_ports = [(1, "GigabitEthernet0/2/0"), (2, "GigabitEthernet0/2/1")]
    for num, name in lldp_ports:
        rows += [(f"{LLDP_LOC}.3.{num}", "4", name), (f"{LLDP_LOC}.4.{num}", "4", name)]
    for num, peer, port in (
        (1, "zt-agg1-sim", "GigabitEthernet0/1/0"),
        (2, "zt-agg2-sim", "GigabitEthernet0/1/1"),
    ):
        idx = f"0.{num}.1"
        rows += [
            (f"{LLDP_REM}.4.{idx}", "2", "4"),
            (f"{LLDP_REM}.5.{idx}", "4x", f"00e0fc{num:06x}"),
            (f"{LLDP_REM}.6.{idx}", "2", "5"),
            (f"{LLDP_REM}.7.{idx}", "4", port),
            (f"{LLDP_REM}.8.{idx}", "4", port),
            (f"{LLDP_REM}.9.{idx}", "4", peer),
        ]
    for peer, state in (("198.18.0.1", 6), ("198.18.0.2", 1)):
        rows += [
            (f"{BGP}.1.{peer}", "64", peer),
            (f"{BGP}.2.{peer}", "2", str(state)),
            (f"{BGP}.3.{peer}", "2", "2"),
            (f"{BGP}.7.{peer}", "64", peer),
            (f"{BGP}.9.{peer}", "2", "65000"),
        ]
    rows += [
        (f"{OSPF}.1.198.18.1.1.0", "64", "198.18.1.1"),
        (f"{OSPF}.3.198.18.1.1.0", "64", "198.18.0.1"),
        (f"{OSPF}.6.198.18.1.1.0", "2", "8"),
    ]
    for peer in ("198.18.0.1", "198.18.0.2"):
        rows.append((f"{LDP}.2.198.18.0.10.0.0.1.{peer}.0.0", "2", "5"))
    te_idx = "1.0.3323068426.3323068417"
    rows += [
        (f"{TE}.5.{te_idx}", "4", "Tunnel1"),
        (f"{TE}.10.{te_idx}", "2", "1"),
        (f"{TE}.34.{te_idx}", "2", "1"),
        (f"{TE}.35.{te_idx}", "2", "1"),
    ]
    for pw, peer, oper in ((1, "198.18.0.1", 1), (2, "198.18.0.2", 2)):
        rows += [
            (f"{PW}.9.{pw}", "4x", ipx(peer)),
            (f"{PW}.12.{pw}", "66", str(100 * pw)),
            (f"{PW}.32.{pw}", "4", f"pw-servicio-{100 * pw}"),
            (f"{PW}.33.{pw}", "4", f"desc-{pw:03d}"),
            (f"{PW}.37.{pw}", "2", "1"),
            (f"{PW}.38.{pw}", "2", str(oper)),
        ]
    vrf = "4.118.114.102.49"  # "vrf1"
    rows += [
        (f"{VRF}.3.{vrf}", "4", "desc-vrf"),
        (f"{VRF}.4.{vrf}", "4", "65000:1"),
        (f"{VRF}.6.{vrf}", "2", "1"),
        (f"{VRF}.7.{vrf}", "66", "2"),
    ]

    def key(row: tuple[str, str, str]) -> tuple[int, ...]:
        return tuple(int(p) for p in row[0].split("."))

    out = []
    for oid, tag, value in sorted(rows, key=key):
        if "\n" in value:  # multi-line text travels hex-encoded in snmprec
            tag, value = "4x", value.encode().hex()
        out.append(f"{oid}|{tag}|{value}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--variant", choices=["rediscovery"])
    args = parser.parse_args()
    sys.stdout.write("\n".join(build(args.variant)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
