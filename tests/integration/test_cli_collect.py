"""collect_cli.py and anonymize_cli.py (tools/) against the simulated devices of zt-lab-cli."""

from pathlib import Path

import pytest

from tests.walk_tools import load

collect = load("collect_cli")
cli_anon = load("anonymize_cli")

LAB = Path(__file__).parents[2] / "lab" / "cli-sim"
HOST = "172.31.10.101"  # huawei_vrp persona


def _password() -> str:
    for line in (LAB / "devices.conf").read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == HOST:
            return parts[4]
    raise AssertionError("lab device missing from devices.conf")


@pytest.mark.parametrize("transport", ["ssh", "telnet"])
def test_collect_matches_device_output_and_anonymizes(
    transport: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTC_PASSWORD", _password())
    out = tmp_path / "raw"
    code = collect.main(
        [
            *("--vendor", "huawei", "--host", HOST, "--user", "ztlab", "--transport", transport),
            *("--out", str(out), "--only", "version,lldp_neighbor_brief", "--pause", "0"),
        ]
    )
    assert code == 0, "is the lab up? Run `make lab-up`"
    source = (LAB / "outputs" / "huawei_vrp" / "display_lldp_neighbor_brief.txt").read_text()
    assert [
        ln.rstrip()
        for ln in (out / "lldp_neighbor_brief.txt").read_text().split("\n")
        if ln.strip()
    ] == [ln.rstrip() for ln in source.split("\n") if ln.strip()]
    anon = tmp_path / "anon"
    mapping = tmp_path / "mapping.json"
    assert (
        cli_anon.main([str(out), "-o", str(anon), "--map", str(mapping), "--name", "zt-agg1-sim"])
        == 0
    )
    assert "zt-agg1-sim" not in (anon / "lldp_neighbor_brief.txt").read_text()
    assert "ztlab" not in (out / "collect.meta").read_text()
    assert _password() not in (out / "collect.meta").read_text()


def test_collect_rejects_commands_outside_its_list() -> None:
    vendor = collect.VENDORS["huawei"]
    allowed = {cmd for cmd, _ in vendor.commands.values()}
    for line in (
        "system-view",
        "reboot",
        "save",
        "display current-configuration | include a",
        "undo shutdown",
    ):
        with pytest.raises(collect.RefusedError):
            collect.guard(vendor, line, allowed)
    with pytest.raises(collect.RefusedError):
        collect.build_command(vendor, "not_a_key", {})
    assert (
        collect.main(
            [
                "--vendor",
                "huawei",
                "--host",
                HOST,
                "--user",
                "x",
                "--out",
                "/nonexistent-zt",
                "--only",
                "reboot",
            ]
        )
        == 2
    )
