"""Write lab/recordings/synthetic/ericsson-minilink-ficticio.snmprec: a FICTITIOUS Ericsson
MINI-LINK Traffic Node written for zt-nms (M11, ADR-044). Every value is invented; nothing comes
from a real device or from any customer.

It exists because the lab recording of a real TN (librenms/ericsson-tn_tn) has no adaptive
modulation (ACM) or capacity data. The OIDs of XF-RADIOLINK-RLT-MIB used here are the ones that MIB
defines (it compiles in the repo), but the values are made up: what this node proves is that the
profile reads those tables, NOT that a real TN answers them that way.

It carries: IF-MIB (an Ethernet port, two radio ports, a terminal), the radio tables of
XF-RADIOLINK-PTP-RADIO-MIB (Tx/Rx power, Tx state, frequency, RAU temperature), the terminal
tables of XF-RADIOLINK-PTP-TERMINAL-MIB (ES/SES/BBE/UAS, bit pipe capacity) and the carrier
termination table of XF-RADIOLINK-RLT-MIB (status, current ACM, selected max ACM, capacities).
Carrier 1 runs below its capacity ceiling (a drop in modulation); carrier 2 runs at it.
Python standard library only.

    python3 lab/scripts/gen_ericsson_minilink_ficticio.py \
        > lab/recordings/synthetic/ericsson-minilink-ficticio.snmprec
"""

from __future__ import annotations

import sys

SYS = "1.3.6.1.2.1.1"
IF = "1.3.6.1.2.1.2.2.1"
IFX = "1.3.6.1.2.1.31.1.1.1"
RF_IF = "1.3.6.1.4.1.193.81.3.4.3.1.2.1"  # xfRFIFEntry (index ifIndex)
RF_PWR = "1.3.6.1.4.1.193.81.3.4.3.1.3.1"  # xfRFPowerEntry (index ifIndex)
RAU = "1.3.6.1.4.1.193.81.3.4.3.1.1.1"  # xfRAUEntry (index entPhysicalIndex)
TERM_PERF = "1.3.6.1.4.1.193.81.3.4.1.1.4.1"  # xfRLPtpTerminalPerformanceEntry (index ifIndex)
TERM_X = "1.3.6.1.4.1.193.81.3.4.1.1.14.1"  # xfRLPtpTerminalXEntry (index entLogicalIndex)
CARRIER = "1.3.6.1.4.1.193.81.3.4.5.1.3.1"  # xfCarrierTerminationEntry (index entLogicalIndex)

# ifIndex, name, ifType, oper, speed Mbps
IFACES = [
    (101, "ficticio-ge-1", 6, 1, 1000),
    (201, "ficticio-radio-1", 6, 1, 1000),
    (202, "ficticio-radio-2", 6, 1, 1000),
    (301, "ficticio-terminal-1", 6, 1, 1000),
]
# ifIndex -> (rau entity index, Tx oper (3 on, 4 standby), Tx dBm, Rx dBm x10, RAU temp C,
#             Tx/Rx kHz)
RADIOS = {
    201: (7001, 3, 24, -412, 38, (7_650_000, 7_160_000)),
    202: (7002, 4, 24, -415, 36, (7_650_000, 7_160_000)),
}
# entLogicalIndex -> (oper 3 up, acm index, selected max acm, licensed kbps, actual kbps)
# acm index: 3 * (modulation order position) + (1 Strong, 2 Std, 3 Light); 13 = 128QAMStrong,
# 22 = 1024QAMStrong.
CARRIERS = {
    1: (3, 13, 22, 800_000, 480_000),  # below its ceiling: a drop in modulation
    2: (3, 22, 22, 800_000, 800_000),  # at its ceiling
}


def build() -> list[str]:
    rows: list[tuple[str, str, str]] = [
        (
            f"{SYS}.1.0",
            "4",
            "MINI-LINK Traffic Node (FICTITIOUS lab device written for zt-nms, not real equipment)",
        ),
        (f"{SYS}.2.0", "6", "1.3.6.1.4.1.193.81.1.1.3"),
        (f"{SYS}.3.0", "67:numeric", "rate=100,initial=8640000"),
        (f"{SYS}.4.0", "4", "zt-nms lab (fictitious device)"),
        (f"{SYS}.5.0", "4", "zt-minilink-ficticio"),
        (f"{SYS}.6.0", "4", "location-lab"),
    ]
    for idx, name, iftype, oper, speed in IFACES:
        rows += [
            (f"{IF}.1.{idx}", "2", str(idx)),
            (f"{IF}.2.{idx}", "4", name),
            (f"{IF}.3.{idx}", "2", str(iftype)),
            (f"{IF}.4.{idx}", "2", "1500"),
            (f"{IF}.5.{idx}", "66", str(speed * 1_000_000)),
            (f"{IF}.7.{idx}", "2", "1"),
            (f"{IF}.8.{idx}", "2", str(oper)),
            (f"{IF}.10.{idx}", "65", "1000"),
            (f"{IF}.14.{idx}", "65", "0"),
            (f"{IF}.16.{idx}", "65", "1000"),
            (f"{IF}.20.{idx}", "65", "0"),
            (f"{IFX}.1.{idx}", "4", name),
            (f"{IFX}.15.{idx}", "66", str(speed)),
            (f"{IFX}.18.{idx}", "4", "ficticio"),
        ]
    for ifidx, (rau, oper, tx, rx10, temp, (txf, rxf)) in RADIOS.items():
        rows += [
            (f"{RF_IF}.1.{ifidx}", "66", str(txf)),
            (f"{RF_IF}.2.{ifidx}", "66", str(rxf)),
            (f"{RF_IF}.7.{ifidx}", "2", str(oper)),
            (f"{RF_IF}.8.{ifidx}", "2", "3"),
            (f"{RF_PWR}.1.{ifidx}", "2", str(tx)),
            (f"{RF_PWR}.10.{ifidx}", "2", str(rx10)),
            (f"{RAU}.8.{rau}", "2", str(temp)),
        ]
    rows += [
        (f"{TERM_PERF}.1.301", "65", "86400"),
        (f"{TERM_PERF}.2.301", "65", "12"),
        (f"{TERM_PERF}.3.301", "65", "1"),
        (f"{TERM_PERF}.4.301", "65", "40"),
        (f"{TERM_PERF}.5.301", "65", "0"),
        (f"{TERM_X}.7.1", "2", "800000"),
    ]
    for ent, (oper, acm, acm_max, lic, cap) in CARRIERS.items():
        rows += [
            (f"{CARRIER}.3.{ent}", "2", str(oper)),
            (f"{CARRIER}.7.{ent}", "2", str(acm)),
            (f"{CARRIER}.8.{ent}", "2", str(acm_max)),
            (f"{CARRIER}.12.{ent}", "2", str(lic)),
            (f"{CARRIER}.13.{ent}", "2", str(cap)),
        ]

    def key(row: tuple[str, str, str]) -> tuple[int, ...]:
        return tuple(int(p) for p in row[0].split("."))

    return [f"{oid}|{tag}|{value}" for oid, tag, value in sorted(rows, key=key)]


def main() -> int:
    sys.stdout.write("\n".join(build()) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
