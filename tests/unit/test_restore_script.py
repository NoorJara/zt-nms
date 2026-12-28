# ruff: noqa: E501
"""Exercise the installed restore entry point with an isolated Docker command double."""

import os
import shutil
import signal
import subprocess
import time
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
def test_failed_or_interrupted_restore_leaves_the_installation_untouched(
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
  *" pg_restore -f /dev/null "*) cat > "$RESTORE_TEST_CHECKED"; exit "${RESTORE_TEST_CHECK_RC:-0}" ;;
  *" pg_restore "*) cat > "$RESTORE_TEST_RESTORED"; printf '%s' "$RESTORE_TEST_LOG" >&2; exit "$RESTORE_TEST_RC" ;;
  *" SELECT count(*) FROM app_user "*) printf '1\n' ;;
  *" psql "*) cat >> "$RESTORE_TEST_SQL" ;;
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
        stdin=subprocess.DEVNULL,
        env={
            "PATH": f"{tmp_path}:{os.defpath}",
            "RESTORE_TEST_TRACE": str(trace),
            "RESTORE_TEST_RC": str(restore_code),
            "RESTORE_TEST_LOG": log,
            "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
            "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
            "RESTORE_TEST_SQL": str(tmp_path / "sql"),
        },
    )
    assert result.returncode == expected
    calls = trace.read_text().splitlines()
    assert any(" pg_restore " in call for call in calls)
    swapped = any("RENAME TO" in call for call in calls)
    # the application is stopped and the databases swapped only when the restore completed; a failed
    # one never touches the current database or the running application (A1-02)
    assert any(" stop zt-api " in call for call in calls) == (expected == 0)
    assert swapped == (expected == 0)
    assert not any('DROP DATABASE IF EXISTS "fixture" ' in call for call in calls)
    assert (calls[-1].endswith(" up -d --wait")) == (expected == 0)
    assert any("timescaledb_post_restore()" in call for call in calls) == (expected == 0)


DOCKER_DOUBLE = """#!/usr/bin/env bash
printf '%s\n' "$*" >> "$RESTORE_TEST_TRACE"
case " $* " in
  *" stop zt-api "*) exit "${RESTORE_TEST_STOP_RC:-0}" ;;
  *" up -d --wait zt-db "*) exit 0 ;;
  *" up -d --wait"*)
    if [ -n "${RESTORE_TEST_BLOCK_UP:-}" ] && [ ! -e "$RESTORE_TEST_TRACE.upped" ]; then
      touch "$RESTORE_TEST_TRACE.upped"; sleep "$RESTORE_TEST_BLOCK_UP"
    fi
    exit "${RESTORE_TEST_UP_RC:-0}" ;;
  *" pg_restore -f /dev/null "*)
    cat > "$RESTORE_TEST_CHECKED"
    if [ -n "${RESTORE_TEST_SWAP:-}" ]; then rm -f "$RESTORE_TEST_SWAP"; fi  # path changes after the check
    exit "${RESTORE_TEST_CHECK_RC:-0}" ;;
  *" pg_restore "*) cat > "$RESTORE_TEST_RESTORED"; exit 0 ;;
  *"RENAME TO"*)
    if [ -n "${RESTORE_TEST_BLOCK:-}" ]; then sleep "$RESTORE_TEST_BLOCK"; fi
    exit "${RESTORE_TEST_RENAME_RC:-0}" ;;
  *"ALLOW_CONNECTIONS true"*) if [ -n "${RESTORE_TEST_NO_ALLOW:-}" ]; then exit 1; fi ;;
  *"SELECT datname FROM pg_database"*) printf '%b\n' "${RESTORE_TEST_DBLIST:-}" ;;
  *"datallowconn"*) printf 't\n' ;;
  *"count(*) FROM pg_database WHERE datname='fixture'"*) printf '%s\n' "${RESTORE_TEST_MAIN_DB:-1}" ;;
  *"count(*) FROM pg_database"*) printf '1\n' ;;
  *" SELECT count(*) FROM app_user "*) printf '1\n' ;;
  *" psql "*) cat >> "$RESTORE_TEST_SQL" ;;
esac
"""


def _installation(tmp_path: Path) -> Path:
    install = tmp_path / "opt"
    (install / "packaging").mkdir(parents=True)
    shutil.copyfile(ROOT / "packaging/zt-restore.sh", install / "packaging/zt-restore.sh")
    (install / ".env").write_text("ZTNMS_DB_NAME=fixture\nZTNMS_DB_USER=fixture\n")
    (install / "docker-compose.yml").touch()
    double = tmp_path / "bin" / "docker"
    double.parent.mkdir()
    double.write_text(DOCKER_DOUBLE)
    double.chmod(0o700)
    return install


def _run(
    install: Path,
    tmp_path: Path,
    dump_arg: str,
    cwd: Path,
    check_rc: int = 0,
    swap: str = "",
    extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["/bin/bash", str(install / "packaging/zt-restore.sh"), "--yes", dump_arg],
        check=False,
        capture_output=True,
        text=True,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        env={
            "PATH": f"{tmp_path / 'bin'}:{os.defpath}",
            "RESTORE_TEST_TRACE": str(tmp_path / "trace"),
            "RESTORE_TEST_CHECK_RC": str(check_rc),
            "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
            "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
            "RESTORE_TEST_SQL": str(tmp_path / "sql"),
            "RESTORE_TEST_SWAP": swap,
            **(extra or {}),
        },
    )


@pytest.mark.parametrize("kind", ["empty", "unreadable"])
def test_a_backup_that_cannot_be_read_touches_nothing(tmp_path: Path, kind: str) -> None:
    """A1-02: the archive is read before anything is stopped or dropped."""
    install = _installation(tmp_path)
    dump = tmp_path / "bad.dump"
    dump.write_bytes(b"" if kind == "empty" else b"PGDMP-truncated")
    result = _run(install, tmp_path, str(dump), tmp_path, check_rc=0 if kind == "empty" else 1)
    assert result.returncode == 3, result.stderr
    calls = (tmp_path / "trace").read_text().splitlines()
    assert not any(" stop " in c or "DROP DATABASE" in c for c in calls), calls
    assert "no se modificó nada" in result.stderr


def test_a_relative_path_restores_the_file_the_operator_named(tmp_path: Path) -> None:
    """A1-03: «copia.dump» from the caller's directory, not the one in the installation."""
    install = _installation(tmp_path)
    caller = tmp_path / "caller"
    caller.mkdir()
    (caller / "copia.dump").write_text("THE ONE THE OPERATOR NAMED")
    (install / "copia.dump").write_text("ANOTHER FILE WITH THE SAME NAME")
    result = _run(install, tmp_path, "copia.dump", caller)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "checked").read_text() == "THE ONE THE OPERATOR NAMED"
    assert (tmp_path / "restored").read_text() == "THE ONE THE OPERATOR NAMED"


def test_every_session_is_closed_after_a_restore(tmp_path: Path) -> None:
    """A1-05: a session revoked after the backup must not come back with the backup."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(install, tmp_path, str(dump), tmp_path)
    assert result.returncode == 0, result.stderr
    assert "DELETE FROM user_session" in (tmp_path / "sql").read_text()
    calls = (tmp_path / "trace").read_text().splitlines()
    assert calls[-1].endswith(" up -d --wait")  # the application starts after the sessions went


def test_the_file_checked_is_the_file_restored_even_if_the_path_disappears(tmp_path: Path) -> None:
    """B-02 (review): the path is renamed or removed after the check; the same open archive is restored."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("THE CHECKED ARCHIVE")
    result = _run(install, tmp_path, str(dump), tmp_path, swap=str(dump))
    assert not dump.exists()
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "restored").read_text() == "THE CHECKED ARCHIVE"


def test_a_63_character_database_name_is_never_dropped_and_only_what_was_created_is(
    tmp_path: Path,
) -> None:
    """review round 9, B-01/B-02: the staging name must not collapse onto the live database."""
    install = _installation(tmp_path)
    long_name = "d" * 63
    (install / ".env").write_text(f"ZTNMS_DB_NAME={long_name}\nZTNMS_DB_USER=fixture\n")
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    # the restore fails after the staging database exists: it is then dropped, and only it
    result = _run(install, tmp_path, str(dump), tmp_path, check_rc=3)
    assert result.returncode == 3
    result = _run(install, tmp_path, str(dump), tmp_path)
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / "trace").read_text().splitlines()
    created = [
        c.split('CREATE DATABASE "')[1].split('"')[0] for c in calls if "CREATE DATABASE" in c
    ]
    assert created
    assert all(len(name) <= 63 and name != long_name for name in created)
    for call in calls:
        if "DROP DATABASE" in call:
            assert any(f'"{name}"' in call for name in created), call


def test_the_maintenance_database_cannot_be_the_applications(tmp_path: Path) -> None:
    """review round 10, B-02: connections are closed on the swapped databases, never on `postgres`."""
    install = _installation(tmp_path)
    (install / ".env").write_text("ZTNMS_DB_NAME=postgres\nZTNMS_DB_USER=fixture\n")
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(install, tmp_path, str(dump), tmp_path)
    assert result.returncode == 2
    assert (
        not (tmp_path / "trace").exists()
        or "ALLOW_CONNECTIONS" not in (tmp_path / "trace").read_text()
    )


def test_a_restored_database_that_stays_closed_is_not_reported_as_done(tmp_path: Path) -> None:
    """review round 10, B-01: the final allow of connections is verified, not ignored."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(install, tmp_path, str(dump), tmp_path, extra={"RESTORE_TEST_NO_ALLOW": "1"})
    assert result.returncode == 5
    assert "ERROR GRAVE" in result.stderr


def test_an_interruption_during_the_swap_returns_the_service(tmp_path: Path) -> None:
    """review round 10, B-03: SIGTERM while the databases are swapped reopens and restarts."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.defpath}",
        "RESTORE_TEST_TRACE": str(tmp_path / "trace"),
        "RESTORE_TEST_CHECK_RC": "0",
        "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
        "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
        "RESTORE_TEST_SQL": str(tmp_path / "sql"),
        "RESTORE_TEST_SWAP": "",
        "RESTORE_TEST_BLOCK": "3",
    }
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/bash", str(install / "packaging/zt-restore.sh"), "--yes", str(dump)],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    trace = tmp_path / "trace"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:  # wait until the rename (the blocked step) has started
        if trace.exists() and "RENAME TO" in trace.read_text():
            break
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 130, err
    calls = trace.read_text().splitlines()
    assert any("ALLOW_CONNECTIONS true" in c for c in calls)
    assert calls[-1].endswith(" up -d --wait") or any(
        c.endswith(" up -d --wait") for c in calls[-3:]
    )


def test_a_failed_stop_of_the_services_brings_everything_back(tmp_path: Path) -> None:
    """review round 11, B-05: `compose stop` failing half-way must not end the script stopped."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(install, tmp_path, str(dump), tmp_path, extra={"RESTORE_TEST_STOP_RC": "7"})
    assert result.returncode != 0
    calls = (tmp_path / "trace").read_text().splitlines()
    stop = next(i for i, c in enumerate(calls) if " stop zt-api " in c)
    assert any(c.endswith(" up -d --wait") for c in calls[stop:]), calls[stop:]
    assert not any("RENAME TO" in c for c in calls)  # nothing was swapped


def test_a_signal_while_the_application_starts_starts_it_again_and_reports_a_failure(
    tmp_path: Path,
) -> None:
    """review round 11, B-04/B-06: the window stays open until the application is up."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.defpath}",
        "RESTORE_TEST_TRACE": str(tmp_path / "trace"),
        "RESTORE_TEST_CHECK_RC": "0",
        "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
        "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
        "RESTORE_TEST_SQL": str(tmp_path / "sql"),
        "RESTORE_TEST_SWAP": "",
        "RESTORE_TEST_BLOCK_UP": "3",
    }
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/bash", str(install / "packaging/zt-restore.sh"), "--yes", str(dump)],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    upped = tmp_path / "trace.upped"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not upped.exists():
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 130, err
    calls = (tmp_path / "trace").read_text().splitlines()
    assert sum(c.endswith(" up -d --wait") for c in calls) >= 2  # the blocked start, then again
    assert calls[-1].endswith(" up -d --wait")


def test_a_failed_restart_after_a_signal_is_reported(tmp_path: Path) -> None:
    """review round 11, B-06: the failure to start the services is not silent."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.defpath}",
        "RESTORE_TEST_TRACE": str(tmp_path / "trace"),
        "RESTORE_TEST_CHECK_RC": "0",
        "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
        "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
        "RESTORE_TEST_SQL": str(tmp_path / "sql"),
        "RESTORE_TEST_SWAP": "",
        "RESTORE_TEST_BLOCK": "3",
        "RESTORE_TEST_UP_RC": "8",
    }
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/bash", str(install / "packaging/zt-restore.sh"), "--yes", str(dump)],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    trace = tmp_path / "trace"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if trace.exists() and "RENAME TO" in trace.read_text():
            break
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=30)
    assert "no arrancó" in err


def test_a_swap_killed_between_the_renames_is_healed_by_the_next_run(tmp_path: Path) -> None:
    """review round 12, B-01: SIGKILL cannot be trapped; the next run puts the original back."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(
        install,
        tmp_path,
        str(dump),
        tmp_path,
        extra={
            "RESTORE_TEST_MAIN_DB": "0",
            "RESTORE_TEST_DBLIST": "fixture_prev_20261227131538",
        },
    )
    calls = (tmp_path / "trace").read_text().splitlines()
    rename = [c for c in calls if 'RENAME TO "fixture"' in c and "fixture_prev_20261227131538" in c]
    assert rename, calls
    assert result.returncode == 0, result.stderr


def test_nothing_to_heal_and_no_original_stops_before_restoring(tmp_path: Path) -> None:
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(install, tmp_path, str(dump), tmp_path, extra={"RESTORE_TEST_MAIN_DB": "0"})
    assert result.returncode == 5
    assert not (tmp_path / "restored").exists()


def test_healing_never_renames_a_database_that_only_looks_like_the_copy(tmp_path: Path) -> None:
    """review round 13, B-01: `_` is an ordinary character, not an SQL wildcard; only exact names count."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    names = (
        "fixtureXprev_20260201000000\\nfixture_prev_20260301000000x\\n"
        "fixture_prev_2026\\nfixture_prev_20260101000000\\nfixture_prev_x';DROP"
    )
    result = _run(
        install,
        tmp_path,
        str(dump),
        tmp_path,
        extra={"RESTORE_TEST_MAIN_DB": "0", "RESTORE_TEST_DBLIST": names},
    )
    renames = [c for c in (tmp_path / "trace").read_text().splitlines() if "RENAME TO" in c]
    assert result.returncode == 0, result.stderr
    assert renames[0].endswith('"fixture_prev_20260101000000" RENAME TO "fixture"'), renames


def test_healing_with_only_look_alikes_changes_nothing(tmp_path: Path) -> None:
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    result = _run(
        install,
        tmp_path,
        str(dump),
        tmp_path,
        extra={"RESTORE_TEST_MAIN_DB": "0", "RESTORE_TEST_DBLIST": "fixtureXprev_20260201000000"},
    )
    assert result.returncode == 5
    assert not [c for c in (tmp_path / "trace").read_text().splitlines() if "RENAME TO" in c]


def test_a_signal_after_undoing_a_failed_swap_still_restarts_the_application(
    tmp_path: Path,
) -> None:
    """review round 13, B-02: the window stays open until the application is up again."""
    install = _installation(tmp_path)
    dump = tmp_path / "ok.dump"
    dump.write_text("synthetic dump")
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.defpath}",
        "RESTORE_TEST_TRACE": str(tmp_path / "trace"),
        "RESTORE_TEST_CHECK_RC": "0",
        "RESTORE_TEST_CHECKED": str(tmp_path / "checked"),
        "RESTORE_TEST_RESTORED": str(tmp_path / "restored"),
        "RESTORE_TEST_SQL": str(tmp_path / "sql"),
        "RESTORE_TEST_SWAP": "",
        "RESTORE_TEST_RENAME_RC": "1",
        "RESTORE_TEST_BLOCK_UP": "3",
    }
    proc = subprocess.Popen(  # noqa: S603
        ["/bin/bash", str(install / "packaging/zt-restore.sh"), "--yes", str(dump)],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    upped = tmp_path / "trace.upped"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not upped.exists():
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 130, err
    calls = (tmp_path / "trace").read_text().splitlines()
    assert sum(c.endswith(" up -d --wait") for c in calls) >= 2, calls
