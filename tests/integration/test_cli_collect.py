"""collect_cli.py and anonymize_cli.py (tools/) against the simulated devices of zt-lab-cli."""

import asyncio
import shutil
import subprocess
from pathlib import Path

import asyncssh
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


def _trust_lab_key(home: Path) -> None:
    """The operator's «verified by a trustworthy route», for a simulator we have just started."""

    async def read() -> str:
        key = await asyncssh.get_server_host_key(HOST, 22)
        assert key is not None
        return key.export_public_key().decode().strip()

    (home / collect.KNOWN_HOSTS).write_text(f"{HOST} {asyncio.run(read())}\n")


@pytest.mark.parametrize("transport", ["ssh", "telnet"])
def test_collect_matches_device_output_and_anonymizes(
    transport: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZTC_PASSWORD", _password())
    # The simulator makes a new host key on every start: never read the user's saved keys.
    monkeypatch.setenv("HOME", str(tmp_path))
    _trust_lab_key(tmp_path)
    out = tmp_path / "raw"
    code = collect.main(
        [
            *("--vendor", "huawei", "--host", HOST, "--user", "ztlab", "--transport", transport),
            *("--out", str(out), "--only", "version,lldp_neighbor_brief", "--pause", "0"),
            *(["--accept-cleartext-telnet"] if transport == "telnet" else []),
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
        cli_anon.main([str(out), "-o", str(anon), "--map", str(mapping), "--name", "zt-xr-sim"])
        == 0
    )
    assert "zt-xr-sim" not in (anon / "lldp_neighbor_brief.txt").read_text()
    assert "ztlab" not in (out / "collect.meta").read_text()
    assert _password() not in (out / "collect.meta").read_text()


def test_a_changed_host_key_is_refused_with_a_clear_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A saved key that no longer matches stops the session before the password, and says why."""
    monkeypatch.setenv("ZTC_PASSWORD", _password())
    monkeypatch.setenv("HOME", str(tmp_path))
    stale = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode().strip()
    (tmp_path / collect.KNOWN_HOSTS).write_text(f"{HOST} {stale}\n")
    code = collect.main(
        [
            *("--vendor", "huawei", "--host", HOST, "--user", "ztlab", "--transport", "ssh"),
            *("--out", str(tmp_path / "raw"), "--only", "version", "--pause", "0"),
        ]
    )
    shown = capsys.readouterr().err
    assert code == 1
    assert "No password was sent" in shown
    assert collect.KNOWN_HOSTS in shown
    assert _password() not in shown


@pytest.mark.parametrize("transport", ["ssh", "telnet"])
def test_nothing_is_sent_to_an_unknown_key_or_in_clear_text_by_default(
    transport: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ZTC_PASSWORD", _password())
    monkeypatch.setenv("HOME", str(tmp_path))  # no key saved
    code = collect.main(
        [
            *("--vendor", "huawei", "--host", HOST, "--user", "ztlab", "--transport", transport),
            *("--out", str(tmp_path / "raw"), "--only", "version", "--pause", "0"),
        ]
    )
    shown = capsys.readouterr().err
    assert code != 0
    assert ("No password was sent" if transport == "ssh" else "clear text") in shown
    assert not (tmp_path / "raw" / "version.txt").exists()
    saved = tmp_path / collect.KNOWN_HOSTS
    assert not saved.exists() or not saved.read_text()  # the unknown key was not accepted


def test_ssh_takes_nothing_from_the_local_configuration(tmp_path: Path) -> None:
    """``ssh -G`` prints what would apply: only the tool's saved keys can make a key trusted."""
    ssh = shutil.which("ssh")
    assert ssh
    known = tmp_path / collect.KNOWN_HOSTS
    argv = collect.ssh_argv(ssh, HOST, 22, "ztlab", known, 5)
    assert argv[1:3] == ["-F", "/dev/null"]
    shown = subprocess.run(  # noqa: S603 - the same fixed argv, only printed
        [argv[0], "-G", *argv[1:]], capture_output=True, text=True, check=True
    ).stdout.splitlines()
    settings = dict(line.split(" ", 1) for line in shown if " " in line)
    assert settings["stricthostkeychecking"] in ("true", "yes")
    assert settings["verifyhostkeydns"] in ("false", "no")
    assert settings["userknownhostsfile"] == str(known)
    assert settings["globalknownhostsfile"] == "/dev/null"
    assert settings.get("knownhostscommand", "none") == "none"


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
