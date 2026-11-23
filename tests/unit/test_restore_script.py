"""Exercise the installed restore entry point with an isolated Docker command double."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXTENSION_ERROR = (
    'pg_restore: error: could not execute query: ERROR:  extension "timescaledb" already exists\n'
)
SUMMARY = "pg_restore: warning: errors ignored on restore: 1\n"


@pytest.mark.parametrize(
    ("restore_code", "log", "expected"),
    [
        (0, "", 0),
        (1, EXTENSION_ERROR + SUMMARY, 0),
        (1, EXTENSION_ERROR, 1),
        (1, EXTENSION_ERROR + "pg_restore: error: corrupt input\n" + SUMMARY, 1),
        (1, "pg_restore: error: relation already exists\n" + SUMMARY, 1),
        (137, "", 137),
        (143, EXTENSION_ERROR + SUMMARY, 143),
    ],
)
def test_failed_or_interrupted_restore_keeps_application_stopped(
    tmp_path: Path, restore_code: int, log: str, expected: int
) -> None:
    scripts = tmp_path / "packaging"
    scripts.mkdir()
    restore = scripts / "zt-restore.sh"
    shutil.copyfile(ROOT / "packaging/zt-restore.sh", restore)
    (tmp_path / ".env").write_text("ZTNMS_DB_NAME=fixture\nZTNMS_DB_USER=fixture\n")
    (tmp_path / "docker-compose.yml").touch()
    dump = tmp_path / "fixture.dump"
    dump.write_text("synthetic dump")
    trace = tmp_path / "trace"
    docker = tmp_path / "docker"
    docker.write_text(
        """#!/usr/bin/env bash
printf '%s\n' "$*" >> "$RESTORE_TEST_TRACE"
case " $* " in
  *" pg_restore "*) cat >/dev/null; printf '%s' "$RESTORE_TEST_LOG" >&2; exit "$RESTORE_TEST_RC" ;;
  *" SELECT count(*) FROM app_user "*) printf '1\n' ;;
esac
"""
    )
    docker.chmod(0o700)
    # Both arguments are files made by this test, and the script is from the checkout.
    result = subprocess.run(  # noqa: S603
        ["/bin/bash", str(restore), "--yes", str(dump)],
        check=False,
        capture_output=True,
        text=True,
        env={
            "PATH": f"{tmp_path}:{os.defpath}",
            "RESTORE_TEST_TRACE": str(trace),
            "RESTORE_TEST_RC": str(restore_code),
            "RESTORE_TEST_LOG": log,
        },
    )
    assert result.returncode == expected
    calls = trace.read_text().splitlines()
    assert any(" stop zt-api " in call for call in calls)
    assert any(" pg_restore " in call for call in calls)
    assert (calls[-1].endswith(" up -d --wait")) == (expected == 0)
    assert any("timescaledb_post_restore()" in call for call in calls) == (expected == 0)
