#!/usr/bin/env python3
# ruff: noqa: E501, S101
"""Generate the interconnected SIMULATED lab from ``lab/topo/topology.yaml`` (LAB ONLY).

    uv run python lab/scripts/gen_lab_topology.py [--check]

Writes ``lab/topo/generated/`` (read by the ``zt-lab-topo`` container):

* ``nodes.conf``    one SNMP v2c node per simulated device (``<ip> <community> <recording>``);
* ``overlays/<ip>.snmprec``  the node's sysName, the ``ifAlias`` of its link ports and an
  ``ifOperStatus`` that follows the state of the link (snmpsim ``subprocess`` variation: it asks
  ``zt-linkstate``, so a link that goes down changes BOTH ends and their LLDP neighbours at once);
* ``devices.conf``  the CLI (SSH/Telnet) devices, in the format of ``zt-lab-cli``;
* ``topology.json`` nodes, links, MACs and sites, for the CLI renderer, the tests and the docs;
* ``TOPOLOGY.md``   the expected topology (diagram and tables);

and, ready to be uploaded from the web (Importar nodos), ``lab/import/lab-topologia.xlsx`` and
``lab/import/lab-topologia.csv``. ``--check`` fails when something drifted (CI of the lab files).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

import openpyxl
import yaml

from ztnms.core import import_template

ROOT = Path(__file__).resolve().parents[2]
TOPO = ROOT / "lab" / "topo"
GEN = TOPO / "generated"
IMPORT = ROOT / "lab" / "import"
RECORDINGS = ROOT / "lab" / "recordings"
CLI_USER, CLI_PASS = "ztlab", "zt-lab-cli-pass"  # LAB FIXTURES of zt-lab-cli, not secrets
CLI_CREDENTIAL = "lab-cli"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2."
IF_OPER = "1.3.6.1.2.1.2.2.1.8."
IF_ALIAS = "1.3.6.1.2.1.31.1.1.1.18."
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SUBNET_RANGE = range(
    110, 128
)  # .2-.127 are reserved for simulated nodes (docker ip_range is .128/25)


class TopologyError(ValueError):
    pass


def ifindex_of(recording: Path) -> dict[str, int]:
    """ifDescr -> ifIndex of a recording (the names the topology may use as ports)."""
    out: dict[str, int] = {}
    for line in recording.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(IF_DESCR):
            oid, _type, value = line.split("|", 2)
            out[value] = int(oid[len(IF_DESCR) :])
    return out


def mac_of(index: int) -> str:
    """The LLDP chassis id of node number ``index``: a locally administered fictitious MAC."""
    return f"02:7a:00:00:00:{index:02x}"


def load() -> dict:
    data = yaml.safe_load((TOPO / "topology.yaml").read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in data["nodes"]}
    if len(nodes) != len(data["nodes"]):
        raise TopologyError("duplicate node id")
    ips = [n["ip"] for n in data["nodes"]]
    names = [n["hostname"] for n in data["nodes"]]
    if len(set(ips)) != len(ips) or len(set(names)) != len(names):
        raise TopologyError("duplicate ip or hostname")
    for n in data["nodes"]:
        last = int(n["ip"].rsplit(".", 1)[1])
        if not n["ip"].startswith("172.31.10.") or last not in SUBNET_RANGE:
            raise TopologyError(
                f"{n['id']}: {n['ip']} is outside 172.31.10.{SUBNET_RANGE.start}-{SUBNET_RANGE.stop - 1}"
            )
        if n["site"] not in data["sites"]:
            raise TopologyError(f"{n['id']}: unknown site {n['site']}")
    seen_ports: set[tuple[str, str]] = set()
    cache: dict[str, dict[str, int]] = {}
    for link in data["links"]:
        for end in ("a", "b"):
            e = link[end]
            node = nodes.get(e["node"])
            if node is None:
                raise TopologyError(f"{link['id']}: unknown node {e['node']}")
            rec = node["recording"]
            cache.setdefault(rec, ifindex_of(RECORDINGS / rec))
            if e["port"] not in cache[rec]:
                raise TopologyError(
                    f"{link['id']}: port {e['port']!r} is not an interface of {rec}"
                )
            key = (e["node"], e["port"])
            if key in seen_ports:
                raise TopologyError(f"{link['id']}: port {key} is used by two links")
            seen_ports.add(key)
            if e["lldp"] and not node["persona"]:
                raise TopologyError(
                    f"{link['id']}: {e['node']} has no CLI persona, so it cannot advertise LLDP"
                )
    data["_ifindex"] = cache
    data["_nodes"] = nodes
    for i, n in enumerate(data["nodes"], start=1):
        n["mac"] = mac_of(i)
    return data


def overlays(data: dict) -> dict[str, str]:
    out: dict[str, list[str]] = {}
    nodes = data["_nodes"]
    link_ports = {(link[e]["node"], link[e]["port"]) for link in data["links"] for e in ("a", "b")}
    for n in data["nodes"]:
        out[n["ip"]] = [f"{SYS_NAME}|4|{n['hostname']}"]
        # the recording's own interface descriptions would name other (real-looking) places and make zt-nms
        # infer links the plan does not have (ADR-041): every port that is not a link of the plan gets an empty one
        mine = {
            idx
            for (nid, port), idx in (
                (k, data["_ifindex"][n["recording"]].get(k[1])) for k in link_ports
            )
            if nid == n["id"] and idx
        }
        for line in (
            (RECORDINGS / n["recording"]).read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            if (
                line.startswith(IF_ALIAS)
                and int(line.split("|", 1)[0][len(IF_ALIAS) :]) not in mine
            ):
                out[n["ip"]].append(f"{line.split('|', 1)[0]}|4|")
    for link in data["links"]:
        for mine, peer in (("a", "b"), ("b", "a")):
            end, other = link[mine], link[peer]
            node = nodes[end["node"]]
            idx = data["_ifindex"][node["recording"]][end["port"]]
            out[node["ip"]].append(
                f"{IF_ALIAS}{idx}|4|to {nodes[other['node']]['hostname']} {other['port']}"
            )
            out[node["ip"]].append(
                f"{IF_OPER}{idx}|2:subprocess|/usr/local/bin/zt-linkstate {link['id']}"
            )
    return {
        ip: "# generated by lab/scripts/gen_lab_topology.py\n" + "\n".join(sorted(lines)) + "\n"
        for ip, lines in out.items()
    }


def topology_json(data: dict) -> str:
    nodes = [
        {
            k: n[k]
            for k in (
                "id",
                "hostname",
                "ip",
                "site",
                "role",
                "tipo_nodo",
                "family",
                "vendor",
                "model",
                "sim",
                "persona",
                "mac",
                "note",
            )
        }
        for n in data["nodes"]
    ]
    links = [
        {"id": link["id"], "kind": link["kind"], "why": link["why"], "a": link["a"], "b": link["b"]}
        for link in data["links"]
    ]
    return (
        json.dumps(
            {"sites": data["sites"], "nodes": nodes, "links": links}, indent=2, ensure_ascii=False
        )
        + "\n"
    )


def import_rows(data: dict) -> list[list[str]]:
    rows = []
    for n in data["nodes"]:
        site = data["sites"][n["site"]]
        row = dict.fromkeys(import_template.HEADER, "")
        row.update(
            ip_gestion=n["ip"], sitio=n["site"], nodo=n["hostname"], tipo_nodo=n["tipo_nodo"],
            latitud=str(site["lat"]), longitud=str(site["lon"]),
            credencial_snmp_primaria=n["snmp_credential"],
            credencial_cli_primaria=CLI_CREDENTIAL if n["persona"] else "",
            protocolo="ssh" if n["persona"] else "ninguno",
            rol=n["role"], vendor=n["vendor"], modelo=n["model"],
            nombre_sitio=site["name"], tipo_sitio=site["tipo"],
        )  # fmt: skip
        rows.append([row[c] for c in import_template.HEADER])
    return rows


def csv_text(data: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(import_template.HEADER)
    w.writerows(import_rows(data))
    return buf.getvalue()


def xlsx_bytes(data: dict) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Nodos del laboratorio"
    ws.append(list(import_template.HEADER))
    for r in import_rows(data):
        ws.append(r)
    buf = io.BytesIO()
    wb.properties.creator = "zt-nms lab"
    wb.properties.created = wb.properties.modified = __import__("datetime").datetime(
        2026, 1, 1
    )  # reproducible
    wb.save(buf)
    return buf.getvalue()


def workbook_rows(source: Path | io.BytesIO) -> list[tuple[object, ...]]:
    workbook = openpyxl.load_workbook(source, read_only=True)
    try:
        sheet = workbook.active
        assert sheet is not None
        return list(sheet.values)
    finally:
        workbook.close()


def diagram(data: dict) -> str:
    lines = ["```mermaid", "graph LR"]
    for n in data["nodes"]:
        lines.append(f'  {n["id"]}["{n["hostname"]}<br/>{n["ip"]}<br/>{n["family"]}"]')
    for link in data["links"]:
        a, b = link["a"], link["b"]
        arrow = "<-->" if a["lldp"] and b["lldp"] else "-->"
        style = "-->" if link["kind"] == "ethernet" else "-.->"
        text = f"{link['id']}: {a['port']} / {b['port']}"
        if a["lldp"] and b["lldp"]:
            lines.append(f'  {a["node"]} {arrow}|"{text}"| {b["node"]}')
        elif a["lldp"]:
            lines.append(f'  {a["node"]} {style}|"{text}"| {b["node"]}')
        elif b["lldp"]:
            lines.append(f'  {b["node"]} {style}|"{text}"| {a["node"]}')
        else:
            lines.append(f'  {a["node"]} -.-|"{text}"| {b["node"]}')
    linked = {link[e]["node"] for link in data["links"] for e in ("a", "b")}
    for n in data["nodes"]:
        if n["id"] not in linked:
            lines.append(f"  %% {n['id']} is isolated on purpose")
    lines.append("```")
    return "\n".join(lines)


def topology_md(data: dict) -> str:
    nodes = data["_nodes"]
    md = ["# Topología esperada del laboratorio (generado)\n",
          "Generado por `lab/scripts/gen_lab_topology.py` desde `lab/topo/topology.yaml`. **Todo es ficticio.** `<-->` = vecinos LLDP recíprocos; `-->` = el vecino solo se ve desde un extremo; `-.-` = enlace de transporte.\n",
          diagram(data), "\n## Nodos\n",
          "| Nodo | IP | Sitio | Rol | Familia | Simulación | CLI |", "|---|---|---|---|---|---|---|"]  # fmt: skip
    for n in data["nodes"]:
        md.append(
            f"| `{n['hostname']}` | {n['ip']} | {n['site']} | {n['role']} | {n['family']} | **{n['sim']}** | {n['persona'] or '—'} |"
        )
    md += [
        "\n## Enlaces y vecinos LLDP esperados\n",
        "| Enlace | Extremo A | Extremo B | LLDP | Tipo | Para qué |",
        "|---|---|---|---|---|---|",
    ]
    for link in data["links"]:
        a, b = link["a"], link["b"]
        lldp = (
            "recíproco"
            if a["lldp"] and b["lldp"]
            else (
                "solo "
                + (nodes[a["node"]]["hostname"] if a["lldp"] else nodes[b["node"]]["hostname"])
            )
        )
        md.append(
            f"| {link['id']} | `{nodes[a['node']]['hostname']}` `{a['port']}` | `{nodes[b['node']]['hostname']}` `{b['port']}` | {lldp} | {link['kind']} | {link['why']} |"
        )
    md += ["\n## Familias con simulación genérica o ficticia (pendientes de datos reales)\n"]
    for n in data["nodes"]:
        if n["sim"] != "recording":
            md.append(f"- **{n['family']}** (`{n['hostname']}`, {n['sim']}): {n['note']}")
    md += ["\n## Familias con grabación real de un equipo de esa familia\n"]
    for n in data["nodes"]:
        if n["sim"] == "recording":
            md.append(f"- **{n['family']}** (`{n['hostname']}`): {n['note']}")
    return "\n".join(md) + "\n"


def generated_files(data: dict) -> dict[Path, bytes]:
    out: dict[Path, bytes] = {}
    out[GEN / "nodes.conf"] = (
        "# generated by lab/scripts/gen_lab_topology.py\n"
        + "".join(f"{n['ip']}  {n['community']}  {n['recording']}\n" for n in data["nodes"])
    ).encode()
    out[GEN / "devices.conf"] = (
        "# generated: <ip> <persona> <hostname> <user> <password> (LAB FIXTURES)\n"
        + "".join(
            f"{n['ip']}  {n['persona']}  {n['hostname']}  {CLI_USER}  {CLI_PASS}\n"
            for n in data["nodes"]
            if n["persona"]
        )
    ).encode()
    out[GEN / "topology.json"] = topology_json(data).encode()
    out[GEN / "TOPOLOGY.md"] = topology_md(data).encode()
    for ip, text in overlays(data).items():
        out[GEN / "overlays" / f"{ip}.snmprec"] = text.encode()
    out[IMPORT / "lab-topologia.csv"] = csv_text(data).encode()
    out[IMPORT / "lab-topologia.xlsx"] = xlsx_bytes(data)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    files = generated_files(load())
    if args.check:
        stale = [
            p.relative_to(ROOT)
            for p, b in files.items()
            if not p.exists()
            or (
                workbook_rows(p) != workbook_rows(io.BytesIO(b))
                if p.suffix == ".xlsx"
                else p.read_bytes() != b
            )
        ]
        if stale:
            print("stale generated files (run the generator):", *stale, sep="\n  ")
            return 1
        print(f"{len(files)} generated files are up to date")
        return 0
    for old in (GEN / "overlays").glob("*.snmprec") if (GEN / "overlays").exists() else []:
        old.unlink()
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    print(f"{len(files)} files written under lab/topo/generated and lab/import")
    return 0


if __name__ == "__main__":
    sys.exit(main())
