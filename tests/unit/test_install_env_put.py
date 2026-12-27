"""A1-04: the installer writes passwords and the master key into .env without ever putting the value
in a process argument list (visible to every local user through `ps`)."""

from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[2] / "packaging" / "install.sh"
SECRET = "S3cr3t|&\\/'\"$x`y` z=1"  # characters that break a sed expression or a shell


def _function(name: str) -> str:
    match = re.search(rf"^{name}\(\) \{{.*?^\}}\n", INSTALL.read_text(), re.S | re.M)
    assert match, name
    return match.group(0)


def run(body: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    script = "set -u\n" + _function("env_put") + body
    return subprocess.run(  # noqa: S603
        ["bash", "-c", script],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin", "VALUE": SECRET},
    )


def test_the_value_is_written_exactly_and_the_rest_of_the_file_is_kept(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1\nZTNMS_SECRET_KEY=\nB=2\nZTNMS_SECRET_KEY=duplicate\n")
    env.chmod(0o600)
    done = run(f'env_put "{env}" ZTNMS_SECRET_KEY "$VALUE"', tmp_path)
    assert done.returncode == 0, done.stderr
    assert env.read_text().splitlines() == ["A=1", f"ZTNMS_SECRET_KEY={SECRET}", "B=2"]
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_a_missing_key_is_appended(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    assert run(f'env_put "{env}" NEW_KEY value', tmp_path).returncode == 0
    assert env.read_text().splitlines() == ["A=1", "NEW_KEY=value"]


def test_the_value_never_appears_in_an_argument_list(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("ZTNMS_DB_PASSWORD=cambiar\n")
    log = tmp_path / "argv.log"
    # every external program the function runs is logged with its arguments
    shim = (
        'for c in awk mktemp chmod mv rm; do eval "$c() { printf \'%s\\n\' \\"$c \\$*\\" '
        f'>> {log}; command $c \\"\\$@\\"; }}"; done\n'
    )
    done = run(shim + f'env_put "{env}" ZTNMS_DB_PASSWORD "$VALUE"', tmp_path)
    assert done.returncode == 0, done.stderr
    assert env.read_text() == f"ZTNMS_DB_PASSWORD={SECRET}\n"
    assert "awk" in log.read_text()  # the shim really saw the call
    assert SECRET not in log.read_text()
    assert "S3cr3t" not in log.read_text()
