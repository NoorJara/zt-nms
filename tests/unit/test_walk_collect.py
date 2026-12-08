"""tools/collect_walk.sh with a fake snmpbulkwalk, and the permissions of everything it leads to."""

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from tests.walk_tools import TOOLS, load

anon = load("anonymize_walk")
summary = load("summarize_walk")

BASE = "1.3.6.1.4.1.2011.5.25.31.1.1"
HOST = "198.18.55.7"
SECRET = "comunidad-inventada"
FAKE = f"""#!/usr/bin/env bash
[[ "$1" == --version ]] && {{ echo fake; exit 0; }}
oid="${{@: -1}}" host="${{@: -2:1}}"
case "$oid" in
  {BASE}.1.1.5) echo ".$oid.9 = INTEGER: 40" ;;
  {BASE}.1.1.7) echo ".$oid = No Such Object available on this agent at this OID" ;;
  {BASE}.1.1.11) echo ".$oid = No more variables left in this MIB View"
                 echo "Timeout: No Response from $host" >&2; exit 1 ;;
  {BASE}.3.1.5) echo "snmpbulkwalk: Authentication failure for $host {SECRET}" >&2; exit 1 ;;
  {BASE}.3.1.7) echo ".$oid = No more variables left in this MIB View"; exec sleep 5 ;;
  {BASE}.3.1.8) echo "something odd with $host" >&2; exit 2 ;;
  *) echo ".$oid = No Such Instance currently exists at this OID" ;;
esac
"""


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _collect(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "bin" / "snmpbulkwalk"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(FAKE)
    fake.chmod(0o755)
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(  # noqa: S603 - our own script and a fake client
        [bash, str(TOOLS / "collect_walk.sh"), "--host", HOST, "--out", str(tmp_path / "n"),
         "--pause", "0", "--branch-limit", "1", *args],
        env={**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "ZTW_COMMUNITY": SECRET},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )  # fmt: skip


def test_statuses_without_the_device_address_and_private_files(tmp_path: Path) -> None:
    for name in ("n.walk", "n.meta"):  # left by an earlier run, readable by everybody
        (tmp_path / name).write_text("viejo")
        (tmp_path / name).chmod(0o644)

    result = _collect(tmp_path, "--solo-huawei")

    assert result.returncode == 0, result.stderr
    meta = (tmp_path / "n.meta").read_text()
    assert HOST not in meta
    assert SECRET not in meta
    status = {oid: word for oid, (word, _) in summary.meta_status(tmp_path / "n.meta").items()}
    assert len(status) == 34
    assert status[f"{BASE}.1.1.5"] == "ok"
    assert status[f"{BASE}.1.1.7"] == "absent"
    # an error or a cut is never rewritten as "absent"
    assert status[f"{BASE}.1.1.11"] == "error"
    assert status[f"{BASE}.3.1.7"] == "time-limit"
    assert "error: timeout" in meta
    assert "error: authentication" in meta
    assert "error: rc=2" in meta
    assert HOST in result.stderr  # the operator still sees the detail on screen
    assert _mode(tmp_path / "n.walk") == 0o600
    assert _mode(tmp_path / "n.meta") == 0o600


def test_only_huawei_asks_for_nothing_else(tmp_path: Path) -> None:
    assert _collect(tmp_path, "--solo-huawei").returncode == 0
    asked = [x.split()[1] for x in (tmp_path / "n.meta").read_text().splitlines() if x[:1] != "#"]
    assert len(asked) == 34
    assert all(oid.startswith("1.3.6.1.4.1.2011.") for oid in asked)

    result = _collect(tmp_path, "--solo-huawei", "--extra", "1.3.6.1.2.1.1")
    assert result.returncode != 0
    assert "--extra" in result.stderr


@pytest.mark.parametrize("existing", [False, True])
def test_converter_and_anonymizer_outputs_are_private(tmp_path: Path, existing: bool) -> None:
    walk = tmp_path / "n.walk"
    walk.write_text(".1.3.6.1.2.1.1.5.0 = Hex-STRING: 50 45 2D 31\n")
    snmprec, out = tmp_path / "n.snmprec", tmp_path / "anon.snmprec"
    mapping = tmp_path / "map.json"
    report = tmp_path / "anon.snmprec.report.txt"
    if existing:
        for path in (snmprec, out, mapping.with_suffix(".json.tmp"), report):
            path.write_text("viejo")
            path.chmod(0o644)
    previous = os.umask(0o022)
    try:
        with snmprec.open("w") as stdout:
            subprocess.run(  # noqa: S603 - our own script
                [sys.executable, str(TOOLS / "walk2snmprec.py"), str(walk)],
                stdout=stdout,
                check=True,
                timeout=60,
            )
        assert anon.main([str(snmprec), "-o", str(out), "--map", str(mapping)]) == 0
    finally:
        os.umask(previous)
    for path in (snmprec, out, mapping, report):
        assert _mode(path) == 0o600, path.name
