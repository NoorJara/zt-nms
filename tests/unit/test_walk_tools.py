"""tools/walk2snmprec.py and tools/anonymize_walk.py (stdlib only, for the operator's servers)."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.walk_tools import load

w2s = load("walk2snmprec")
anon = load("anonymize_walk")

WALK = """\
.1.3.6.1.2.1.1.1.0 = Hex-STRING: 48 75 61 77 65 69 20 56 65 72 73 61 74 69 6C 65
20 52 6F 75 74 69 6E 67
.1.3.6.1.2.1.1.2.0 = OID: .1.3.6.1.4.1.2011.2.62.30
.1.3.6.1.2.1.1.3.0 = 270563050
.1.3.6.1.2.1.1.4.0 = ""
.1.3.6.1.2.1.2.2.1.10.3 = Counter32: 1234
.1.3.6.1.2.1.31.1.1.1.6.3 = Counter64: 99999999999
.1.3.6.1.2.1.2.2.1.5.3 = Gauge32: 1000000000
.1.3.6.1.2.1.2.2.1.8.3 = INTEGER: 1
.1.3.6.1.2.1.15.3.1.7.10.20.30.40 = IpAddress: 10.20.30.40
.1.3.6.1.2.1.15.99 = No Such Object available on this agent at this OID
"""


def test_walk_conversion() -> None:
    lines = w2s.convert(WALK.splitlines(keepends=True))
    by_oid = {line.split("|")[0]: line for line in lines}
    assert (
        by_oid["1.3.6.1.2.1.1.1.0"] == "1.3.6.1.2.1.1.1.0|4x|" + b"Huawei Versatile Routing".hex()
    )
    assert by_oid["1.3.6.1.2.1.1.2.0"].endswith("|6|1.3.6.1.4.1.2011.2.62.30")
    assert by_oid["1.3.6.1.2.1.1.3.0"].endswith("|67|270563050")  # -Ot: bare timeticks
    assert by_oid["1.3.6.1.2.1.1.4.0"].endswith("|4|")
    assert by_oid["1.3.6.1.2.1.31.1.1.1.6.3"].endswith("|70|99999999999")
    assert by_oid["1.3.6.1.2.1.15.3.1.7.10.20.30.40"].endswith("|64|10.20.30.40")
    assert "1.3.6.1.2.1.15.99" not in by_oid
    assert lines == sorted(lines, key=lambda line: w2s.oid_key(line.split("|")[0]))


def _hex(text: str) -> str:
    return text.encode().hex()


def _rec(oid: str, tag: str, value: str) -> str:
    return f"{oid}|{tag}|{value}"


PE1 = "\n".join(
    [
        _rec(
            "1.3.6.1.2.1.1.1.0",
            "4x",
            _hex("Huawei VRP (R) software, Version 8.200 (NE40E V800R012)"),
        ),
        _rec("1.3.6.1.2.1.1.2.0", "6", "1.3.6.1.4.1.2011.2.62.30"),
        _rec("1.3.6.1.2.1.1.4.0", "4x", _hex("Juan Perez +56 9 1234 5678")),
        _rec("1.3.6.1.2.1.1.5.0", "4x", _hex("PE-SANTIAGO-01")),
        _rec("1.3.6.1.2.1.1.6.0", "4x", _hex("Av. Siempre Viva 742, Santiago")),
        _rec("1.3.6.1.2.1.2.2.1.2.3", "4x", _hex("GigabitEthernet0/1/0")),
        _rec("1.3.6.1.2.1.2.2.1.6.3", "4x", "00e0fc123456"),
        _rec("1.3.6.1.2.1.31.1.1.1.18.3", "4x", _hex("Cliente ACME enlace a PE-VALPO-02 10.9.9.2")),
        _rec("1.3.6.1.2.1.47.1.1.1.1.11.16842753", "4x", _hex("2102351234ABCD")),
        _rec("1.3.6.1.2.1.15.3.1.7.10.9.9.2", "64", "10.9.9.2"),
        _rec("1.3.6.1.2.1.15.3.1.2.10.9.9.2", "2", "6"),
        _rec("1.0.8802.1.1.2.1.4.1.1.9.0.3.1", "4x", _hex("PE-VALPO-02")),
        _rec("1.0.8802.1.1.2.1.4.1.1.5.0.3.1", "4x", "00e0fcabcdef"),
        _rec("1.0.8802.1.1.2.1.4.2.1.3.0.3.1.1.4.10.9.9.2", "2", "2"),
        _rec("1.3.6.1.2.1.10.166.4.1.3.2.1.6.1.4.10.9.9.2.0.0", "4x", "0a0909020000"),
        _rec(
            "1.3.6.1.2.1.10.166.11.1.2.2.1.3.4" + "".join(f".{b}" for b in b"ACME"),
            "4x",
            _hex("VPN de ACME"),
        ),
        _rec("1.3.6.1.2.1.31.1.1.1.18.4", "4x", _hex("mgmt community=s3cr3tComm")),
        _rec("1.3.6.1.2.1.31.1.1.1.18.5", "4x", ""),
        _rec("1.3.6.1.2.1.14.1.1.0", "64", "255.255.255.0"),
    ]
)
PE2 = "\n".join(
    [
        _rec("1.3.6.1.2.1.1.2.0", "6", "1.3.6.1.4.1.2011.2.360.1.9"),
        _rec("1.3.6.1.2.1.1.5.0", "4x", _hex("PE-VALPO-02")),
        _rec("1.3.6.1.2.1.15.3.1.7.10.9.9.1", "64", "10.9.9.1"),
        _rec("1.0.8802.1.1.2.1.3.2.0", "4x", "00e0fcabcdef"),
        _rec("1.0.8802.1.1.2.1.4.1.1.9.0.7.1", "4x", _hex("PE-SANTIAGO-01")),
        _rec("1.0.8802.1.1.2.1.4.2.1.3.0.7.1.1.4.10.9.9.2", "2", "2"),
    ]
)


def _run(tmp: Path, name: str, body: str, *extra: str) -> tuple[int, dict[str, str]]:
    src = tmp / f"{name}.snmprec"
    src.write_text(body + "\n")
    out = tmp / "out" / f"{name}.snmprec"
    code = anon.main([str(src), "-o", str(out), "--map", str(tmp / "map.json"), *extra])
    records = {line.split("|")[0]: line for line in out.read_text().splitlines()}
    return code, records


def _text(record: str) -> str:
    _, tag, value = record.split("|", 2)
    return bytes.fromhex(value).decode(errors="replace") if tag == "4x" else value


def test_anonymization_is_consistent_and_leak_free(tmp_path: Path) -> None:
    code1, a = _run(tmp_path, "pe1", PE1, "--secret", "s3cr3tComm")
    code2, b = _run(tmp_path, "pe2", PE2)
    assert (code1, code2) == (0, 0)
    blob = "\n".join(_text(r) for r in a.values()) + "\n".join(a)

    for original in (
        "PE-SANTIAGO-01",
        "PE-VALPO-02",
        "Juan Perez",
        "Siempre Viva",
        "ACME",
        "2102351234ABCD",
        "10.9.9.2",
        "s3cr3tComm",
    ):
        assert original not in blob, original
    assert "123456" not in a["1.3.6.1.2.1.2.2.1.6.3"]  # MAC host part replaced...
    assert _text_hex(a["1.3.6.1.2.1.2.2.1.6.3"]).startswith("00e0fc")  # ...vendor OUI kept

    mapping = json.loads((tmp_path / "map.json").read_text())
    fake_peer = mapping["ip"]["10.9.9.2"]
    fake_name = mapping["name"]["PE-VALPO-02"]
    # Same device seen from both walks gets the same substitutes (topology stays coherent).
    assert _text(b["1.3.6.1.2.1.1.5.0"]) == fake_name
    assert _text(a["1.0.8802.1.1.2.1.4.1.1.9.0.3.1"]) == fake_name
    assert f"1.3.6.1.2.1.15.3.1.7.{fake_peer}" in a
    assert _text(a[f"1.3.6.1.2.1.15.3.1.7.{fake_peer}"]) == fake_peer
    assert f"1.0.8802.1.1.2.1.4.2.1.3.0.3.1.1.4.{fake_peer}" in a
    assert f"1.0.8802.1.1.2.1.4.2.1.3.0.7.1.1.4.{fake_peer}" in b
    assert _text_hex(b["1.0.8802.1.1.2.1.3.2.0"]) == _text_hex(a["1.0.8802.1.1.2.1.4.1.1.5.0.3.1"])
    # LDP identifier (binary IP + label space) rewritten too.
    ldp = next(r for o, r in a.items() if o.startswith("1.3.6.1.2.1.10.166.4."))
    assert _text_hex(ldp)[:8] != "0a090902"
    # Kept as-is: model/version text, interface names, netmasks, empty values, sysObjectID.
    assert "NE40E V800R012" in _text(a["1.3.6.1.2.1.1.1.0"])
    assert _text(a["1.3.6.1.2.1.2.2.1.2.3"]) == "GigabitEthernet0/1/0"
    assert a["1.3.6.1.2.1.14.1.1.0"].endswith("|255.255.255.0")
    assert a["1.3.6.1.2.1.31.1.1.1.18.5"].endswith("|")
    assert _text(a["1.3.6.1.2.1.31.1.1.1.18.4"]) == "REDACTED"
    # VRF name in the index replaced, with its length re-encoded.
    vrf = [o for o in a if o.startswith("1.3.6.1.2.1.10.166.11.1.2.2.1.3.")]
    assert len(vrf) == 1
    assert vrf[0].split(".")[14] == str(len(mapping["vrf"]["ACME"]))

    report = (tmp_path / "out" / "pe1.snmprec.report.txt").read_text()
    assert "CONFIDENCIAL" in report
    assert "ninguna" in report
    assert (tmp_path / "map.json").stat().st_mode & 0o077 == 0  # mapping is private


def _text_hex(record: str) -> str:
    return record.split("|", 2)[2]


def test_leak_check_fails_when_something_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A name that also appears in a column the tool does not treat must be caught by the leak check.
    body = "\n".join(
        [
            _rec("1.3.6.1.2.1.1.5.0", "4x", _hex("CORE-9")),
            _rec("1.3.6.1.4.1.9999.1.0", "4x", _hex("CORE-9")),  # replaced as text -> no leak
        ]
    )
    code, _ = _run(tmp_path, "x", body)
    assert code == 0
    monkeypatch.setattr(anon.Anonymizer, "_rewrite_one", lambda self, r: r)  # simulate a bug
    code, _ = _run(tmp_path, "y", body)
    assert code == 2


def _arcs(data: bytes) -> str:
    return ".".join(str(b) for b in data)


def test_huawei_tables_hide_peers_vrfs_alarm_text_and_targets(tmp_path: Path) -> None:
    base = "1.3.6.1.4.1.2011.5.25"
    v6 = bytes.fromhex("26001f180000000000000000000000aa")
    body = "\n".join(
        [
            _rec(f"{base}.177.1.1.1.1.4.0.1.1.1.4.10.9.9.2", "2", "1"),
            _rec(f"{base}.177.1.1.1.1.6.0.1.1.1.4.10.9.9.2", "4x", _hex("VRF-ACME")),
            _rec(f"{base}.177.1.1.1.1.4.0.2.1.2.16.{_arcs(v6)}", "2", "2"),
            _rec(f"{base}.180.1.8.1.2.7.{_arcs(b'nmsACME')}.5", "2", "123"),
            _rec(f"{base}.180.1.8.1.3.7.{_arcs(b'nmsACME')}.5", "4x", _hex("peer ACME down")),
        ]
    )
    code, out = _run(tmp_path, "hw", body)
    assert code == 0
    blob = "\n".join(_text(r) for r in out.values()) + "\n".join(out)
    for original in ("ACME", "10.9.9.2", _arcs(v6), _arcs(b"nmsACME")):
        assert original not in blob, original
    mapping = json.loads((tmp_path / "map.json").read_text())
    assert f"{base}.177.1.1.1.1.4.0.1.1.1.4.{mapping['ip']['10.9.9.2']}" in out
    assert list(mapping["ipv6"]) == [v6.hex()]
    # same shape as the device: the alarm index still ends in its number
    assert all(o.endswith(".5") for o in out if o.startswith(f"{base}.180."))


def test_collector_walks_every_column_the_huawei_profile_reads() -> None:
    root = Path(__file__).resolve().parents[2]
    script = (root / "tools" / "collect_walk.sh").read_text()
    walked = re.findall(r'^\s*"\w+\|([\d.]+)\|', script, re.MULTILINE)
    profile = yaml.safe_load((root / "profiles" / "huawei-vrp.yaml").read_text())

    def tables(node: object) -> Iterator[dict[str, Any]]:
        if isinstance(node, dict):
            if "entry" in node and "columns" in node:
                yield node
            for value in node.values():
                yield from tables(value)
        elif isinstance(node, list):
            for value in node:
                yield from tables(value)

    found = list(tables(profile))
    assert found
    for table in found:
        for column in table["columns"].values():
            oid = f"{table['entry']}.{column}" if isinstance(column, int) else str(column)
            assert any(oid == w or oid.startswith(w + ".") for w in walked), (table["id"], oid)


def test_huawei_descriptions_targets_and_zoned_peers_do_not_survive(tmp_path: Path) -> None:
    """The four leaks the independent review reported (invented data)."""
    base = "1.3.6.1.4.1.2011.5.25"
    zoned = bytes([10, 9, 9, 2, 0, 0, 0, 7])
    v6z = bytes.fromhex("26001f180000000000000000000000bb00000009")
    utf = "gestión".encode()
    body = "\n".join(
        [
            _rec(f"{base}.31.1.1.10.1.8.0.1", "4x", _hex("Ventilador CLIENTE-X")),
            _rec(f"{base}.31.1.1.10.1.9.0.1", "4x", _hex("FAN-NODO-X")),
            _rec(f"{base}.31.1.1.18.1.9.0.1", "4x", _hex("Fuente POP-X")),
            _rec(f"{base}.177.1.1.1.1.4.0.1.1.3.8.{_arcs(zoned)}", "2", "3"),
            _rec(f"{base}.177.1.1.1.1.4.0.2.1.4.20.{_arcs(v6z)}", "2", "4"),
            # a host name as peer address: replaced, the row stays
            _rec(f"{base}.177.1.1.1.1.4.0.1.1.16.6.{_arcs(b'peer-x')}", "2", "16"),
            _rec(f"{base}.180.1.8.1.2.{len(utf)}.{_arcs(utf)}.5", "2", "1"),
            # looks like a substitute and would collide with the first one
            _rec(f"{base}.180.1.8.1.2.10.{_arcs(b'target-001')}.5", "2", "2"),
        ]
    )
    code, out = _run(tmp_path, "hw2", body)
    assert code == 0
    blob = "\n".join(_text(r) for r in out.values()) + "\n".join(out)
    for original in ("CLIENTE-X", "NODO-X", "POP-X", "10.9.9.2", _arcs(utf), _arcs(b"peer-x"),
                     _arcs(v6z[:16])):  # fmt: skip
        assert original not in blob, original
    ip = json.loads((tmp_path / "map.json").read_text())["ip"]["10.9.9.2"]
    assert f"{base}.177.1.1.1.1.4.0.1.1.3.8.{ip}.0.0.0.1" in out  # zone replaced by a number
    assert len([o for o in out if o.startswith(f"{base}.180.")]) == 2  # no row lost
    assert len([o for o in out if o.startswith(f"{base}.177.")]) == 3


def test_huawei_is_a_closed_list(tmp_path: Path) -> None:
    """Nothing of Huawei leaves unless the profile reads it, and no text of it stays."""
    base = "1.3.6.1.4.1.2011.5.25"
    body = "\n".join(
        [
            _rec(f"{base}.31.1.1.1.1.5.100", "2", "42"),  # CPU: stays
            _rec(f"{base}.31.1.1.1.1.12.100", "4x", _hex("BOM CLIENTE-X")),  # unused column
            _rec(f"{base}.31.1.1.3.1.4.100", "4x", _hex("serie CLIENTE-X")),  # unused column
            _rec(f"{base}.31.1.1.3.1.24.100", "4x", _hex("CLIENTE-X 2600:1f18::aa")),
            _rec(f"{base}.31.1.1.3.1.25.100", "4x", "0a090902"),  # binary
            _rec("1.3.6.1.4.1.2011.99.1.1.7." + _arcs(b"CLIENTE-X"), "2", "1"),  # unknown table
            _rec(f"{base}.31.1.1.10.1.8.1.2.3.4.5.6", "4x", _hex("x")),  # index too long
            _rec(f"{base}.31.1.1.1.1.7.100", "68", "9f78"),  # opaque value
        ]
    )
    code, out = _run(tmp_path, "closed", body)
    assert code == 0
    assert sorted(out) == [
        f"{base}.31.1.1.1.1.5.100",
        f"{base}.31.1.1.3.1.24.100",
        f"{base}.31.1.1.3.1.25.100",
    ]
    assert _text(out[f"{base}.31.1.1.3.1.24.100"]).startswith("desc-")
    assert _text(out[f"{base}.31.1.1.3.1.25.100"]).startswith("desc-")
    report = (tmp_path / "out" / "closed.snmprec.report.txt").read_text()
    assert "row dropped (not read by the profile): 3" in report
    assert "row dropped (unknown index or value form): 2" in report


def test_a_substitute_is_never_a_real_value(tmp_path: Path) -> None:
    alarm = "1.3.6.1.4.1.2011.5.25.180.1.8.1.2"
    body = "\n".join(
        [
            _rec("1.3.6.1.2.1.1.5.0", "4x", _hex("node-001")),
            # first real target already looks like the first substitute
            _rec(f"{alarm}.10.{_arcs(b'target-001')}.5", "2", "1"),
            # text «ff» and the byte 0xFF are different names
            _rec(f"{alarm}.2.{_arcs(b'ff')}.5", "2", "2"),
            _rec(f"{alarm}.1.255.5", "2", "3"),
        ]
    )
    code, out = _run(tmp_path, "same", body)
    assert code == 0
    assert _text(out["1.3.6.1.2.1.1.5.0"]) != "node-001"
    assert f"{alarm}.10.{_arcs(b'target-001')}.5" not in out
    assert len([o for o in out if o.startswith(alarm)]) == 3


def test_the_closed_list_is_what_the_profile_reads() -> None:
    root = Path(__file__).resolve().parents[2]
    profile = yaml.safe_load((root / "profiles" / "huawei-vrp.yaml").read_text())
    read = {
        t["entry"]: tuple(sorted(t["columns"].values()))
        for t in profile["discover"]
        if t["entry"].startswith(anon.HW_ENTERPRISE)
    }
    assert {e: tuple(sorted(c)) for e, (c, _) in anon.HW_TABLES.items()} == read
    script = (root / "tools" / "collect_walk.sh").read_text()
    walked = set(re.findall(r'^\s*"huawei\w+\|([\d.]+)\|', script, re.MULTILINE))
    assert walked == {f"{e}.{c}" for e, columns in read.items() for c in columns}
