# ruff: noqa: E501, PT018
"""The interconnected lab's source of truth and the files generated from it: consistent topology (ports
that exist, LLDP only where a CLI exists, a redundant link, an isolated node), generated files up to
date, and import files that the web importer understands without manual mapping."""

import csv
import importlib.util
import io
import sys
from pathlib import Path

from ztnms.core import candidates, import_template, pops, xlsx_reader
from ztnms.core import inventory as inv

ROOT = Path(__file__).parents[2]
_spec = importlib.util.spec_from_file_location(
    "gen_lab_topology", ROOT / "lab" / "scripts" / "gen_lab_topology.py"
)
assert _spec is not None and _spec.loader is not None
gen = importlib.util.module_from_spec(_spec)
sys.modules["gen_lab_topology"] = gen
_spec.loader.exec_module(gen)

CREDENTIALS = {"lab-huawei", "lab-ericsson", "lab-raisecom", "lab-generic", "lab-cli"}


def test_the_plan_is_consistent_and_has_the_shapes_the_lab_must_show() -> None:
    data = gen.load()  # raises on a port that does not exist, a duplicate IP, LLDP without a CLI...
    nodes, links = data["_nodes"], data["links"]
    linked = {link[e]["node"] for link in links for e in ("a", "b")}
    isolated = [n for n in nodes if n not in linked]
    assert len(isolated) == 1  # one node with no link at all
    uplinks = [
        link
        for link in links
        if "atn" in (link["a"]["node"], link["b"]["node"])
        and "acsr" not in (link["a"]["node"], link["b"]["node"])
    ]
    assert len(uplinks) == 2  # the access node has two uplinks: the redundant link
    reciprocal = [link for link in links if link["a"]["lldp"] and link["b"]["lldp"]]
    one_sided = [link for link in links if link["a"]["lldp"] != link["b"]["lldp"]]
    assert len(reciprocal) >= 4 and len(one_sided) >= 2
    assert {n["tipo_nodo"] for n in nodes.values()} >= {
        "PE",
        "R6K",
        "ATN",
        "ACSR",
    }  # the families of the scope
    assert any(link["kind"] == "transport" for link in links)  # and a transport link
    assert {n["sim"] for n in nodes.values()} >= {
        "recording",
        "generic",
        "ficticio",
    }  # what still needs real data is named


def test_generated_files_are_up_to_date() -> None:
    files = gen.generated_files(gen.load())
    stale = [
        str(p.relative_to(ROOT))
        for p, b in files.items()
        if p.suffix != ".xlsx" and (not p.exists() or p.read_bytes() != b)
    ]
    assert stale == [], "run: uv run python lab/scripts/gen_lab_topology.py"


def test_import_files_are_understood_by_the_web_importer() -> None:
    data = gen.load()
    text = (ROOT / "lab" / "import" / "lab-topologia.csv").read_text(encoding="utf-8")
    sheet = candidates.sheet_from_text(text)
    assert tuple(sheet.columns) == import_template.HEADER
    mapping = candidates.guess_mapping(sheet.columns)
    for key in (
        "ip",
        "pop",
        "nombre",
        "rol",
        "tipo_nodo",
        "modelo",
        "perfil",
        "cred_cli",
        "protocolo",
        "lat",
        "lon",
    ):
        assert key in mapping, key  # no manual mapping needed
    xlsx = xlsx_reader.read_workbook(
        (ROOT / "lab" / "import" / "lab-topologia.xlsx").read_bytes(),
        max_bytes=1 << 20,
        max_rows=100,
    )
    assert xlsx.columns == list(import_template.HEADER)
    assert (
        xlsx.rows == [list(r) for r in csv.reader(io.StringIO(text))][1:]
    )  # the Excel and the CSV say the same
    roles = {r.value for r in inv.NodeRole}
    for row in sheet.rows:
        r = dict(zip(sheet.columns, row, strict=True))
        assert inv.normalize_ip(r["ip_gestion"]).startswith(
            "172.31.10.1"
        )  # the simulated lab network
        assert pops.validate_nemonico(r["sitio"]) == r["sitio"]
        assert r["rol"] in roles and r["tipo_nodo"] in {"PE", "R6K", "ATN", "ACSR", "OTRO"}
        assert r["credencial_snmp_primaria"] in CREDENTIALS
        assert (r["credencial_cli_primaria"] in CREDENTIALS) == (r["protocolo"] == "ssh")
        # nomenclature: the access (Huawei) and Ericsson equipment carry the site as the LAST segment of the name
        if r["vendor"] == "Ericsson" or (r["vendor"] == "Huawei" and r["rol"] == "acceso"):
            assert r["nodo"].rsplit("-", 1)[-1] == r["sitio"], r["nodo"]
    assert len(sheet.rows) == len(data["nodes"])
