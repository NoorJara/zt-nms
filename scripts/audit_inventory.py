"""Inventory of versioned files by audit area (ZT-NMS_Equipo.md).

Usage: audit_inventory.py [status.tsv]

Prints area, file counts and, when a status file (path<TAB>status<TAB>who) is given, how many are
reviewed / partial / pending / excluded. It reads git only; it never writes.
"""

from __future__ import annotations

import collections
import subprocess
import sys

AREAS = [
    (
        "1 instalación y actualización",
        (
            "packaging/",
            "scripts/install",
            "scripts/test_",
            "scripts/build_bundle",
            "scripts/testenv",
            "docker",
            "Makefile",
            "src/ztnms/migrations/",
            "src/ztnms/core/preflight",
            "src/ztnms/core/migrations",
            "src/ztnms/core/key_rotation",
        ),
    ),
    (
        "2 inventario, importación, perfiles, políticas",
        (
            "src/ztnms/core/import",
            "src/ztnms/core/inventory",
            "src/ztnms/core/node_",
            "src/ztnms/core/pops",
            "src/ztnms/core/policy",
            "src/ztnms/core/monpolicy",
            "src/ztnms/core/monitor_choice",
            "src/ztnms/core/xlsx",
            "src/ztnms/core/export",
            "src/ztnms/core/names",
            "src/ztnms/core/nemonico",
            "src/ztnms/core/expected",
            "src/ztnms/modules/discovery",
            "profiles/",
            "validations/",
        ),
    ),
    (
        "3 SNMP, CLI, Telnet, SAFE",
        (
            "src/ztnms/modules/snmp",
            "src/ztnms/modules/cli",
            "src/ztnms/core/ssh_hostkey",
            "src/ztnms/core/secrets",
            "tools/",
        ),
    ),
    (
        "4 poller, workers, salud",
        (
            "src/ztnms/modules/poller",
            "src/ztnms/modules/selfhealth",
            "src/ztnms/core/workers",
            "src/ztnms/core/fleet",
            "src/ztnms/core/pipeline",
            "src/ztnms/core/coverage",
            "src/ztnms/core/series",
            "src/ztnms/core/selfnode",
            "src/ztnms/core/node_status",
        ),
    ),
    (
        "5 datos, series y grafos",
        ("src/ztnms/modules/datasources", "src/ztnms/core/weekly", "src/ztnms/modules/connectors"),
    ),
    (
        "6 alarmas, notificaciones, traps",
        (
            "src/ztnms/modules/alerting",
            "src/ztnms/modules/trapd",
            "src/ztnms/core/event_texts",
            "lab/traps",
        ),
    ),
    (
        "7 LLDP, topología, OSPF/MPLS, fuentes externas",
        (
            "src/ztnms/modules/topology",
            "src/ztnms/core/impact",
            "src/ztnms/core/site_status",
            "lab/topo",
            "lab/cli-sim",
        ),
    ),
    (
        "8 API, interfaz, permisos, auditoría",
        ("src/ztnms/web/", "src/ztnms/core/roles", "src/ztnms/i18n", "src/ztnms/locale"),
    ),
    (
        "9 IA, MCP, documentación, anomalías",
        (
            "src/ztnms/modules/ai",
            "src/ztnms/modules/mibdb",
            "src/ztnms/modules/validators",
            "src/ztnms/modules/about",
            "docs/",
        ),
    ),
    (
        "10 pruebas, CI, laboratorio, idiomas",
        ("tests/", "lab/", ".github/", "mibs/", "pyproject", "uv.lock", "scripts/"),
    ),
]


def area_of(path: str) -> str:
    for name, prefixes in AREAS:
        if path.startswith(prefixes):
            return name
    return "0 sin área (raíz y otros)"


def main() -> None:
    files = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
    status: dict[str, str] = {}
    if len(sys.argv) > 1:
        with open(sys.argv[1], encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        for line in lines:
            parts = line.split("\t")
            if len(parts) >= 2:
                status[parts[0]] = parts[1]
    count: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for f in files:
        count[area_of(f)][status.get(f, "pendiente")] += 1
    print(
        f"{'área':52} {'total':>6} {'revisado':>9} {'parcial':>8} {'pendiente':>10} {'excluido':>9}"
    )
    for name in sorted(count):
        c = count[name]
        print(
            f"{name:52} {sum(c.values()):6d} {c['revisado']:9d} {c['parcial']:8d} "
            f"{c['pendiente']:10d} {c['excluido']:9d}"
        )


if __name__ == "__main__":
    main()
