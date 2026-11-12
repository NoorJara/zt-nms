"""tools/anonymize_cli.py (stdlib only, for the operator's servers)."""

import json
from pathlib import Path

from tests.walk_tools import load

cli_anon = load("anonymize_cli")

DISPLAY = """\
<ZT-PE-REAL>display version
Huawei Versatile Routing Platform Software
Router ESN: 2102351ABCDEF123
Local Intf  Neighbor Dev      Neighbor Intf
GE0/2/0     CLIENTE-ACME-SW1  GE0/0/1
Management 10.20.30.40/24 gateway 10.20.30.1 mask 255.255.255.0
MAC a1b2-c3d4-e5f6 and 00:1e:10:aa:bb:cc
interface GigabitEthernet0/2/0
 description Enlace a CLIENTE ACME
 snmp-agent community read s3cr3t-comm
<ZT-PE-REAL>
"""


def test_anonymize_cli_dir_is_consistent_and_leak_free(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    (src / "display_version.txt").write_text(DISPLAY)
    (src / "collect.meta").write_text("host=10.20.30.40\nvendor=huawei\n")
    mapping = tmp_path / "mapping.json"
    out = tmp_path / "out"
    code = cli_anon.main(
        [
            str(src),
            "-o",
            str(out),
            "--map",
            str(mapping),
            "--name",
            "CLIENTE-ACME-SW1",
            "--secret",
            "s3cr3t-comm",
        ]
    )
    assert code == 0
    text = (out / "display_version.txt").read_text()
    meta = (out / "collect.meta").read_text()
    for original in (
        "ZT-PE-REAL",
        "10.20.30.40",
        "10.20.30.1",
        "2102351ABCDEF123",
        "CLIENTE-ACME-SW1",
        "a1b2-c3d4-e5f6",
        "ACME",
        "s3cr3t-comm",
    ):
        assert original not in text
    assert "255.255.255.0" in text  # netmask kept
    assert "REDACTED" in text
    assert "Huawei Versatile Routing Platform" in text
    real_ip = "10.20.30.40"
    fake_ip = json.loads(mapping.read_text())["ip"][real_ip]
    assert fake_ip in text
    assert f"host={fake_ip}" in meta  # same substitute across files
    assert oct(mapping.stat().st_mode & 0o777) == "0o600"


def test_anonymize_cli_reuses_mapping_between_runs(tmp_path: Path) -> None:
    src = tmp_path / "in"
    src.mkdir()
    (src / "a.txt").write_text("<R1>\nneighbour 10.9.9.9\n")
    mapping = tmp_path / "m.json"
    assert cli_anon.main([str(src), "-o", str(tmp_path / "o1"), "--map", str(mapping)]) == 0
    first = (tmp_path / "o1" / "a.txt").read_text()
    assert cli_anon.main([str(src), "-o", str(tmp_path / "o2"), "--map", str(mapping)]) == 0
    assert (tmp_path / "o2" / "a.txt").read_text() == first
