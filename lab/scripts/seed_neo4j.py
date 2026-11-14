"""Seed the FICTITIOUS transport graph into the lab Neo4j (zt-lab-neo4j). M12, ADR-045.

Everything here is invented: places ZL001..ZL015 ("Lugar ficticio N"), hosts, ports, radios and
services. Nothing comes from a real network. It reproduces the STRUCTURE and the observed VALUES of
the external graph that zt-nms reads (labels, relationships, tech/tipo_equipo/link_types/
route_roles/port_type/lag_class values, nulls and empty strings), so the queries and the UI can be
tested without the real system.

This is the ONLY writer of Neo4j in the repository: zt-nms itself never writes. It refuses to run
against anything but the lab, and it only touches nodes carrying ``ficticio = true`` (re-running it
deletes and rebuilds exactly those, so it is idempotent).

    uv run python lab/scripts/seed_neo4j.py            # bolt://127.0.0.1:7687
    uv run python lab/scripts/seed_neo4j.py --dry-run  # print the counts only

Some nemonics and management IPs match the zt-nms lab POPs/nodes on purpose, to test the match:
  ZL001 host zl001-agg1 172.31.10.11 (Huawei NE8000 lab node), zl001-agg2 172.31.10.15 (Ericsson SSR),
  ZL002 zl002-atn1 172.31.10.22 (synthetic ATN), ZL009 zl009-er1 172.31.10.16 (Ericsson TN),
  ZL011 zl011-er1 172.31.10.23 (fictitious MINI-LINK), ZL005 zl005-hw1 172.31.10.17.
"""

# ruff: noqa: E501  (data tables and Cypher text read better on one line)
from __future__ import annotations

import argparse
import os
import sys
import zlib
from typing import Any
from urllib.parse import urlparse

LAB_HOSTS = {"127.0.0.1", "localhost", "zt-lab-neo4j", "172.31.10.30"}
PASSWORD_ENV = "ZT_LAB_NEO4J_PASSWORD"  # noqa: S105
DEFAULT_PASSWORD = "zt-lab-neo4j-pw"  # noqa: S105  # the password of the lab container, not a secret

# --- places ---------------------------------------------------------------------------------------
# INVENTED sites placed in plausible geography of central Chile (Santiago, the coast to Valparaiso and the
# south), so the map shows a real spread and plausible hop lengths (microwave hops 15-30 km, fibre longer).
# They are not real sites. nemo -> (lat, lon, region)
COORDS: dict[str, tuple[float, float, str]] = {
    "ZL001": (-33.4489, -70.6693, "Región Ficticia A"),  # core, Santiago centre
    "ZL002": (-33.3860, -70.7990, "Región Ficticia A"),  # west of the core
    "ZL003": (-33.6170, -70.5840, "Región Ficticia A"),  # south of the core
    "ZL004": (-33.0458, -71.6197, "Región Ficticia B"),  # coast (fibre from ZL002)
    "ZL005": (-33.2750, -70.9650, "Región Ficticia A"),  # Huawei chain, towards the north-west
    "ZL006": (-33.2100, -71.1450, "Región Ficticia A"),
    "ZL007": (-33.1180, -71.2900, "Región Ficticia B"),
    "ZL008": (-32.9970, -71.4100, "Región Ficticia B"),
    "ZL009": (-33.8650, -70.7100, "Región Ficticia A"),  # Ericsson chain, towards the south
    "ZL010": (-34.1150, -70.8300, "Región Ficticia A"),
    "ZL011": (-34.3600, -70.7400, "Región Ficticia A"),
    "ZL012": (-32.9100, -71.5000, "Región Ficticia B"),  # Aviat chain along the coast
    "ZL013": (-32.7700, -71.4400, "Región Ficticia B"),
    "ZL014": (-32.6100, -71.3900, "Región Ficticia B"),
    "ZL015": (-35.4300, -71.6500, "Región Ficticia C"),  # isolated, far south
}
PLACES = {
    nemo: (f"Lugar ficticio {int(nemo[2:])}", region, f"Comuna Ficticia {int(nemo[2:])}", lat, lon,
           "ACTIVO" if nemo != "ZL013" else "PLANIFICADO")
    for nemo, (lat, lon, region) in COORDS.items()
}  # fmt: skip

# --- hosts: name -> (nemo, ip, ip_gestion, brand, model, tech, tipo_equipo, agg) -------------------
H: dict[
    str, tuple[str, str | None, str | None, str | None, str | None, str | None, str | None, bool]
]
H = {}


def host(name: str, nemo: str, ip: str | None, brand: str | None, model: str | None,
         tech: str | None, kind: str | None, agg: bool = False, mgmt: str | None = None) -> None:  # fmt: skip
    H[name] = (nemo, ip, mgmt, brand, model, tech, kind, agg)


# FO routers and aggregators (AGG_DEVICE) with ATN, R6K and PE-RAN
host(
    "zl001-agg1",
    "ZL001",
    "172.31.10.11",
    "HUAWEI",
    "NE8000 M8",
    "FO",
    "PE-RAN",
    True,
    "198.18.90.1",
)
host(
    "zl001-agg2", "ZL001", "172.31.10.15", "ERICSSON", "SSR 8020", "FO", "R6K", True, "198.18.90.2"
)
host("zl001-bb1", "ZL001", "198.18.90.3", "HUAWEI", "BBU3900", None, "Baseband")
host("zl001-bb2", "ZL001", "198.18.90.4", "HUAWEI", "BBU5900", None, "Baseband")
host("zl002-atn1", "ZL002", "172.31.10.22", "HUAWEI", "ATN 910C", "FO", "ATN", True, "198.18.90.5")
host("zl002-rp1", "ZL002", "198.18.90.6", "HUAWEI", "RRU3971", None, "Radio P")
host("zl003-r6k1", "ZL003", "198.18.90.10", "ERICSSON", "Router 6672", "FO", "R6K", True)
host("zl003-ran1", "ZL003", "198.18.90.11", "NOKIA", "AirScale", None, "RAN P")
host("zl004-atn1", "ZL004", "198.18.90.12", "HUAWEI", "ATN 950C", "FO", "ATN", True, "198.18.90.13")
host("zl004-pe1", "ZL004", "198.18.90.14", "HUAWEI", "NE40E", "FO", "PE-RAN", True)
host("zl004-rp1", "ZL004", "198.18.90.15", "HUAWEI", "RRU3971", None, "Radio P")
# Huawei microwave chain ZL005-ZL008: Slot + Port, TOPOLOGY_LINK
for n, (zl, ip) in enumerate(
    [("ZL005", "172.31.10.17"), ("ZL006", "198.18.91.2"), ("ZL007", "198.18.91.3"),
     ("ZL008", "198.18.91.4")], 1):  # fmt: skip
    host(f"{zl.lower()}-hw1", zl, ip, "HUAWEI", "RTN 950A", "MMOO", None)
    host(f"{zl.lower()}-bb1", zl, f"198.18.91.{10 + n}", "HUAWEI", "BBU3900", None, "Baseband")
    host(f"{zl.lower()}-rp1", zl, f"198.18.91.{20 + n}", "HUAWEI", "RRU3971", None, "Radio P")
# Ericsson microwave chain ZL009-ZL011
host("zl009-er1", "ZL009", "172.31.10.16", "ERICSSON", "MINI-LINK TN", "MMOO", None)
host("zl010-er1", "ZL010", "198.18.92.2", "ERICSSON", "MINI-LINK 6352", "MMOO", None)
host("zl010-er2", "ZL010", "198.18.92.3", "ERICSSON", "MINI-LINK 6352", "MMOO_BE", None)  # E band
host("zl011-er1", "ZL011", "172.31.10.23", "ERICSSON", "MINI-LINK TN", "MMOO", None)
host("zl011-er2", "ZL011", "198.18.92.5", "ERICSSON", "MINI-LINK 6352", "MMOO_BE", None)
for zl, n in (("ZL009", 1), ("ZL010", 2), ("ZL011", 3)):
    host(f"{zl.lower()}-rp1", zl, f"198.18.92.{20 + n}", "ERICSSON", "RRU 2203", None, "Radio P")
    host(
        f"{zl.lower()}-ran1", zl, f"198.18.92.{30 + n}", "ERICSSON", "Baseband 6630", None, "RAN P"
    )
# Aviat microwave chain ZL012-ZL014: no Slot, no TOPOLOGY_LINK
for zl, n in (("ZL012", 1), ("ZL013", 2), ("ZL014", 3)):
    host(f"{zl.lower()}-av1", zl, f"198.18.93.{n}", "AVIAT", "WTM 4800", "MMOO", None)
    host(f"{zl.lower()}-ran1", zl, f"198.18.93.{20 + n}", "NOKIA", "AirScale", None, "RAN P")
# ZL015: hosts with null/empty properties (the UI and the queries must tolerate them)
H["zl015-x1"] = ("ZL015", "198.18.94.1", None, None, "", None, None, False)
H["zl015-x2"] = ("ZL015", None, None, "HUAWEI", None, "", "", False)
H["zl015-x3"] = ("ZL015", "198.18.94.3", None, "", None, None, None, False)

# --- links ------------------------------------------------------------------------------------------
# (a, b, techs, link_types, source_ports, target_ports, line_count)
TOPO: list[tuple[str, str, list[str], list[str], list[str], list[str], int]] = [
    ("zl001-agg1", "zl001-agg2", ["FO"], ["FO"], ["100GE1/0/1"], ["100GE0/0/1"], 2),
    ("zl001-agg1", "zl002-atn1", ["FO"], ["FO"], ["100GE1/0/2"], ["10GE0/0/1"], 1),
    ("zl001-agg2", "zl003-r6k1", ["FO"], ["FO"], ["100GE0/0/2"], ["100GE0/1"], 1),
    ("zl002-atn1", "zl004-atn1", ["FO"], ["FO"], ["10GE0/0/2"], ["10GE0/0/1"], 1),
    ("zl004-atn1", "zl004-pe1", ["FO"], ["FO"], ["10GE0/0/3"], ["10GE1/0/1"], 1),
    # Huawei chain, hung from the FO ring and then radio hops (physical)
    ("zl002-atn1", "zl005-hw1", ["FO"], ["FO"], ["GE0/0/5"], ["GE1/1"], 1),
    ("zl005-hw1", "zl006-hw1", ["MMOO"], ["RADIO"], ["IF1/1"], ["IF1/1"], 1),
    ("zl006-hw1", "zl007-hw1", ["MMOO"], ["RADIO"], ["IF1/2"], ["IF1/1"], 1),
    ("zl007-hw1", "zl008-hw1", ["MMOO"], ["RADIO"], ["IF1/2"], ["IF1/1"], 1),
    # Ericsson chain; ZL010 -> ZL011 is a DUAL-BAND link (MMOO + MMOO_BE between the same sites)
    ("zl003-r6k1", "zl009-er1", ["FO"], ["FO"], ["10GE0/3"], ["GE-1"], 1),
    ("zl009-er1", "zl010-er1", ["MMOO"], ["RADIO"], ["Carrier 1"], ["Carrier 1"], 1),
    ("zl010-er1", "zl011-er1", ["MMOO"], ["RADIO"], ["Carrier 2"], ["Carrier 1"], 1),
    ("zl010-er2", "zl011-er2", ["MMOO_BE"], ["RADIO"], ["Carrier 1"], ["Carrier 1"], 1),
    # logical links, besides the physical ones
    ("zl001-agg1", "zl004-atn1", ["FO"], ["SERVICE_VLAN"], [], [], 1),
    ("zl002-atn1", "zl003-r6k1", ["FO"], ["SERVICE_VLAN_L1_TN"], [], [], 1),
    ("zl005-hw1", "zl008-hw1", ["MMOO"], ["SERVICE_VLAN"], [], [], 1),
]
# direct (Host)-[:RadioLink]->(Host): the Aviat structure (and its hand-off to the FO network)
RADIOLINKS = [
    ("zl004-atn1", "zl012-av1"),
    ("zl012-av1", "zl013-av1"),
    ("zl013-av1", "zl014-av1"),
]
# Slot/Port/Radio structure of the Huawei and Ericsson microwave hosts (host -> ports)
# (name, interface, alias, port_type, adm_status, lag_class, radio model or None)
PORTS: dict[
    str, list[tuple[str, str, str | None, str | None, str | None, str | None, str | None]]
] = {}
for zl in ("zl005", "zl006", "zl007", "zl008"):
    PORTS[f"{zl}-hw1"] = [
        ("IF1/1", "IF1/1", f"radio {zl} a", "IF_PORT", "UP", None, "OptiX RTN 950A ODU"),
        ("IF1/2", "IF1/2", f"radio {zl} b", "RF_PORT", "UP", None, "OptiX RTN 950A ODU"),
        ("GE1/1", "GE1/1", "uplink", "LAN", "UP", "master", None),
        ("GE1/2", "GE1/2", "uplink-2", "LAN", "DOWN", "SLAVE", None),
        ("DCN1", "DCN1", None, "LAN-DCN", "UP", None, None),
    ]
for zl in ("zl009", "zl010", "zl011"):
    PORTS[f"{zl}-er1"] = [
        ("Carrier 1", "Carrier 1", f"radio {zl}", "RF", "UP", None, "MINI-LINK RAU 2"),
        ("Carrier 2", "Carrier 2", f"radio {zl} b", "RF", "UP", None, "MINI-LINK RAU 2"),
        ("GE-1", "GE-1", "uplink", "LAN", "UP", "MAIN", None),
        ("GE-2", "GE-2", "uplink-2", "LAN", "UP", "slave", None),
    ]
for zl in ("zl010", "zl011"):
    PORTS[f"{zl}-er2"] = [
        ("Carrier 1", "Carrier 1", f"banda E {zl}", "RF_PORT", "UP", None, "MINI-LINK E-band"),
    ]
# Aviat: ports with no slot, reached through CONNECTED_BY_ALIAS
AVIAT_PORTS = {
    f"zl01{n}-av1": [
        (
            f"zl01{n}-av1-eth1",
            "Eth1",
            f"alias zl01{n} eth",
            "LAN" if n != 4 else None,
            "UP",
            "Master",
        ),
        (f"zl01{n}-av1-radio", "Radio 1", f"alias zl01{n} rf", "RF", "UP", None),
    ]
    for n in (2, 3, 4)
}
# services: uid -> (transporte, agg host); route = [(kind, ref, route_id, hop, roles, source)]
SERVICES = {
    "svc-001": ("L2VPN", "zl001-agg1"),
    "svc-002": ("VPLS", "zl002-atn1"),
    "svc-003": ("EVPN", "zl001-agg2"),
    "svc-004": ("L3VPN", "zl004-atn1"),
    "svc-005": ("PW", "zl003-r6k1"),
}
HAS_SERVICE = {
    "svc-001": ["zl001-agg1", "zl005-hw1", "zl008-hw1"],
    "svc-002": ["zl002-atn1", "zl006-hw1"],
    "svc-003": ["zl001-agg2", "zl009-er1", "zl011-er1"],
    "svc-004": ["zl004-atn1", "zl012-av1", "zl014-av1"],
    "svc-005": ["zl003-r6k1", "zl010-er1", "zl010-er2", "zl011-er2"],
}
# CARRIES_SERVICE: (service, kind port|vlan, ref, route_id, hop, route_roles, source)
CARRIES: list[tuple[str, str, str, str, int, Any, str]] = [
    ("svc-001", "port", "zl005-hw1|GE1/1", "r1", 1, ["logical_path"], "service_route"),
    ("svc-001", "port", "zl006-hw1|IF1/1", "r1", 2, ["logical_path"], "service_route"),
    ("svc-001", "port", "zl007-hw1|IF1/1", "r1", 3, ["logical_path"], "service_route"),
    ("svc-001", "vlan", "vlan-101", "r1", 4, ["logical_path"], "service_route"),
    ("svc-002", "port", "zl006-hw1|GE1/1", "r1", 1, "logical_path", "service_route"),
    ("svc-002", "vlan", "vlan-102", "r1", 2, ["logical_path"], "service_route"),
    ("svc-003", "port", "zl009-er1|Carrier 1", "r1", 1, ["logical_path"], "service_route"),
    ("svc-003", "port", "zl010-er1|Carrier 2", "r1", 2, ["logical_path"], "service_route"),
    ("svc-003", "port", "zl010-er2|Carrier 1", "r1", 3, ["dual_band_extension"], "service_route"),
    ("svc-003", "port", "zl011-er2|Carrier 1", "r1", 4, ["dual_band_extension"], "service_route"),
    ("svc-004", "port", "zl012-av1-radio", "r1", 1, ["logical_path"], "service_route"),
    ("svc-004", "port", "zl013-av1-radio", "r1", 2, ["logical_path"], "service_route"),
    (
        "svc-004",
        "vlan",
        "vlan-104",
        "r1",
        3,
        ["logical_path", "dual_band_extension"],
        "service_route",
    ),
    ("svc-005", "port", "zl010-er1|Carrier 1", "r2", 2, "dual_band_extension", "service_route"),
    ("svc-005", "port", "zl011-er1|Carrier 1", "r2", 3, ["logical_path"], "service_route"),
    ("svc-005", "vlan", "vlan-105", "r2", 1, ["logical_path"], "service_route"),
]
VLANS = {"vlan-101": 101, "vlan-102": 102, "vlan-104": 104, "vlan-105": 105}


def build_plan() -> dict[str, Any]:
    """Counts of what the seed creates (also used by --dry-run and by the tests)."""
    ports = sum(len(v) for v in PORTS.values()) + sum(len(v) for v in AVIAT_PORTS.values())
    return {
        "places": len(PLACES),
        "hosts": len(H),
        "topology_links": len(TOPO),
        "radio_links": len(RADIOLINKS),
        "ports": ports,
        "services": len(SERVICES),
        "vlans": len(VLANS),
    }


def check_target(uri: str) -> None:
    host_ = urlparse(uri).hostname or ""
    if host_ not in LAB_HOSTS:
        raise SystemExit(f"refused: {host_!r} is not the lab Neo4j ({sorted(LAB_HOSTS)})")


def _clean(props: dict[str, Any]) -> dict[str, Any]:
    """Keep None out of the parameter map: Neo4j does not store null, the property just is absent
    (which is how the real graph presents a missing value)."""
    return {k: v for k, v in props.items() if v is not None}


def seed(tx: Any) -> None:
    # Reseed: remove what an earlier run created (only fictitious nodes) and rebuild it.
    tx.run("MATCH (n {ficticio: true}) DETACH DELETE n")
    for nemo, (name, region, comuna, lat, lon, state) in PLACES.items():
        tx.run(
            "CREATE (:Lugar {nemo: $nemo, nombre_lugar: $name, region: $region, comuna: $comuna,"
            " latitud: $lat, longitud: $lon, estado: $state, ficticio: true})",
            nemo=nemo, name=name, region=region, comuna=comuna, lat=lat, lon=lon, state=state,
        )  # fmt: skip
    for name, (nemo, ip, mgmt, brand, model, tech, kind, agg) in H.items():
        props = _clean(
            {"name": name, "nemo": nemo, "ip": ip, "marca": brand, "modelo": model, "tech": tech,
             "tipo_equipo": kind, "zabbix_id": f"zx-{name}", "chassis_id": f"aa:bb:cc:{zlib.crc32(name.encode()) % 255:02x}:00:01",
             "lldp_sys_name": name, "ip_gestion": mgmt, "ficticio": True}
        )  # fmt: skip
        extra = ":AGG_DEVICE" if agg else ""
        tx.run(
            f"MATCH (l:Lugar {{nemo: $nemo}}) CREATE (h:Host{extra} $props) "
            "CREATE (h)-[:LOCATED_IN]->(l)",
            nemo=nemo, props=props,
        )  # fmt: skip
    for a, b, techs, types, sp, tp, lines in TOPO:
        tx.run(
            "MATCH (a:Host {name: $a}), (b:Host {name: $b}) CREATE (a)-[:TOPOLOGY_LINK "
            "{techs: $techs, link_types: $types, source_ports: $sp, target_ports: $tp,"
            " line_count: $n, source: 'topology_link_projection'}]->(b)",
            a=a, b=b, techs=techs, types=types, sp=sp, tp=tp, n=lines,
        )  # fmt: skip
    for a, b in RADIOLINKS:
        tx.run(
            "MATCH (a:Host {name: $a}), (b:Host {name: $b}) CREATE (a)-[:RadioLink]->(b)", a=a, b=b
        )
    # Slot -> Port -> Radio -> RadioLink (one RadioLink node shared by the two radios of a hop)
    for hname, ports in PORTS.items():
        tx.run(
            "MATCH (h:Host {name: $h}) CREATE (h)-[:HAS_SLOT]->"
            "(:Slot {uid: $uid, slot_id: '1', name: 'slot-1', card: 'IF', ficticio: true})",
            h=hname, uid=f"{hname}|slot1",
        )  # fmt: skip
        for pname, iface, alias, ptype, adm, lag, radio in ports:
            props = _clean({"uid": f"{hname}|{pname}", "port_id": pname, "name": pname,
                            "interface": iface, "alias": alias, "port_type": ptype,
                            "adm_status": adm, "lag_class": lag, "ficticio": True})  # fmt: skip
            tx.run(
                "MATCH (:Host {name: $h})-[:HAS_SLOT]->(s:Slot) CREATE (s)-[:HAS_PORT]->(p:Port $props)",
                h=hname, props=props,
            )  # fmt: skip
            if radio:
                tx.run(
                    "MATCH (p:Port {uid: $puid}) CREATE (p)-[:HAS_RADIO]->"
                    "(:Radio {uid: $ruid, radio_id: $rid, modelo_radio: $model, ficticio: true})",
                    puid=f"{hname}|{pname}", ruid=f"{hname}|{pname}|radio", rid=pname, model=radio,
                )  # fmt: skip
    # radios of one radio hop use the same RadioLink node
    for a, b, _t, types, sp, tp, _n in TOPO:
        if types != ["RADIO"]:
            continue
        uid = f"rl|{a}|{b}"
        tx.run("CREATE (:RadioLink {uid: $uid, type: 'RF', ficticio: true})", uid=uid)
        for host_, port in ((a, sp[0]), (b, tp[0])):
            tx.run(
                "MATCH (r:Radio {uid: $ruid}), (l:RadioLink {uid: $uid}) CREATE (r)-[:USES_LINK]->(l)",
                ruid=f"{host_}|{port}|radio", uid=uid,
            )  # fmt: skip
    for hname, ports in AVIAT_PORTS.items():
        for uid, iface, alias, ptype, adm, lag in ports:
            props = _clean({"uid": uid, "port_id": iface, "name": iface, "interface": iface,
                            "alias": alias, "port_type": ptype, "adm_status": adm,
                            "lag_class": lag, "ficticio": True})  # fmt: skip
            tx.run(
                "MATCH (h:Host {name: $h}) CREATE (h)-[:CONNECTED_BY_ALIAS]->(:Port $props)",
                h=hname, props=props,
            )  # fmt: skip
    for uid, (transporte, agg) in SERVICES.items():
        tx.run(
            "CREATE (:PCS_SERVICE {uid: $uid, transporte: $t, equipo_agg: $agg, ficticio: true})",
            uid=uid, t=transporte, agg=agg,
        )  # fmt: skip
    for uid, hosts in HAS_SERVICE.items():
        for hname in hosts:
            tx.run(
                "MATCH (h:Host {name: $h}), (s:PCS_SERVICE {uid: $uid}) CREATE (h)-[:HAS_SERVICE]->(s)",
                h=hname, uid=uid,
            )  # fmt: skip
    for uid, vid in VLANS.items():
        tx.run(
            "CREATE (:Vlan {uid: $uid, vlan_id: $vid, name: $uid, ficticio: true})",
            uid=uid,
            vid=vid,
        )
    # the Huawei GE1/1 ports carry a VLAN and a LAG (HAS_VLAN, USES_LAG)
    tx.run("CREATE (:LAG {uid: 'lag-1', id_lag: 1, ficticio: true})")
    tx.run(
        "MATCH (p:Port) WHERE p.ficticio AND p.lag_class IN ['master', 'SLAVE', 'MAIN', 'slave']"
        " AND p.port_type = 'LAN' MATCH (l:LAG {uid: 'lag-1'}) CREATE (p)-[:USES_LAG]->(l)"
    )
    tx.run(
        "MATCH (p:Port {uid: 'zl005-hw1|GE1/1'}), (v:Vlan {uid: 'vlan-101'}) CREATE (p)-[:HAS_VLAN]->(v)"
    )
    for svc, kind, ref, route, hop, roles, source in CARRIES:
        label = "Port" if kind == "port" else "Vlan"
        tx.run(
            f"MATCH (x:{label} {{uid: $uid}}), (s:PCS_SERVICE {{uid: $svc}}) CREATE (x)-[:CARRIES_SERVICE "
            "{route_id: $route, hop: $hop, route_roles: $roles, source: $source}]->(s)",
            uid=ref, svc=svc, route=route, hop=hop, roles=roles, source=source,
        )  # fmt: skip


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--uri", default="bolt://127.0.0.1:7687")
    ap.add_argument("--user", default="neo4j")
    ap.add_argument("--dry-run", action="store_true", help="print the counts and exit")
    args = ap.parse_args()
    plan = build_plan()
    print("plan:", ", ".join(f"{k}={v}" for k, v in plan.items()))
    if args.dry_run:
        return 0
    check_target(args.uri)
    from neo4j import GraphDatabase

    password = os.environ.get(PASSWORD_ENV, DEFAULT_PASSWORD)
    with (
        GraphDatabase.driver(args.uri, auth=(args.user, password)) as driver,
        driver.session() as session,
    ):
        if True:  # (single block under the with above)
            foreign = session.run(
                "MATCH (n) WHERE n.ficticio IS NULL RETURN count(n) AS c"
            ).single()
            if foreign and foreign["c"]:
                print(f"refused: the database has {foreign['c']} nodes that are not fictitious")
                return 2
            session.execute_write(seed)
            row = session.run("MATCH (n) RETURN count(n) AS n").single()
            print("nodes in the graph:", row["n"] if row else 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
