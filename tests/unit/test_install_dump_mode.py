"""The pre-update dump written by install.sh holds password hashes and encrypted secrets, so it must
be created 0600 (R10-02), as zt-backup.sh does with ``umask 077``."""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALL = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")


def test_pre_update_dump_is_created_under_a_restrictive_umask() -> None:
    m = re.search(r"^\s*\(\s*umask 077;.*pg_dump.*> \"\$dump\"\s*\)", INSTALL, re.M)
    assert m, "the pg_dump redirect must run inside a (umask 077; ...) subshell"


def test_the_subshell_pattern_creates_a_0600_file(tmp_path: Path) -> None:
    out = tmp_path / "x.dump"
    script = f'umask 022; ( umask 077; echo data > "{out}" ); echo -n $?'
    r = subprocess.run(  # noqa: S603 - fixed local script
        ["/bin/bash", "-c", script], capture_output=True, text=True, check=True
    )
    assert r.stdout == "0"
    assert (os.stat(out).st_mode & 0o777) == 0o600


def test_install_script_still_parses() -> None:
    subprocess.run(  # noqa: S603 - fixed local script
        ["/bin/bash", "-n", str(ROOT / "packaging" / "install.sh")], check=True
    )


def test_unsupported_architecture_stops_before_touching_anything(tmp_path: Path) -> None:
    """install.sh must refuse a non-x86_64 host with a clear message (the image is amd64 only)."""
    bundle = tmp_path / "bundle"
    (bundle / "images").mkdir(parents=True)
    (bundle / "VERSION").write_text("0.0.0\n", encoding="utf-8")
    (bundle / "images" / "DB_IMAGE").write_text("db:x\n", encoding="utf-8")
    script = bundle / "install.sh"
    script.write_text(
        (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8"), encoding="utf-8"
    )
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "uname").write_text("#!/bin/sh\necho aarch64\n", encoding="utf-8")
    (fake / "uname").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    r = subprocess.run(  # noqa: S603 - fixed local script
        ["/bin/bash", str(script), "--non-interactive", "--dir", str(tmp_path / "target")],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert r.returncode != 0
    assert "Arquitectura no soportada: aarch64" in r.stdout + r.stderr
    assert not (tmp_path / "target").exists()
