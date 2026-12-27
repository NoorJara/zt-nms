"""The installer's exit code after the post-update comparison: a 40 must not be swallowed."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.unit.test_preflight import atn04_only_pair

SRC = Path(__file__).resolve().parents[2] / "src"
INSTALL = Path(__file__).resolve().parents[2] / "packaging" / "install.sh"


def _function(name: str) -> str:
    text = INSTALL.read_text()
    one_line = re.search(rf"^{name}\(\) \{{[^\n]*\}}\n", text, re.M)
    match = one_line or re.search(rf"^{name}\(\) \{{.*?^\}}\n", text, re.S | re.M)
    assert match, name
    return match.group(0)


def run(body: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    script = "\n".join(
        [
            "set -u",
            _function("pf_after"),
            _function("pf_finish"),
            _function("pf_on_exit"),
            _function("pf_accept_latest"),
            _function("pf_require_reference"),
            _function("pf_latest_id"),
            _function("pf_load_marker"),
            _function("pf_json_field"),
            _function("env_get_raw"),
            _function("say"),
            "PF_FINISHED=0",
            # the real CLI stands in for the container: /preflight is the test directory
            "pf_docker() { local a=(); while [[ $# -gt 0 ]]; do "
            '[[ "$1" == "--dir" ]] && { a+=(--dir "$PF_DIR"); shift 2; continue; }; '
            'a+=("$1"); shift; done; '
            f'PYTHONPATH="{SRC}" "{sys.executable}" -c '
            "'import sys; from ztnms.core.preflight_cli import main; sys.exit(main())' "
            '"${a[@]}"; }',
            f'PF_DIR="{tmp_path}"; UPDATE=1; PF_ACCEPTED_ID=abc',
            body,
        ]
    )
    return subprocess.run(  # noqa: S603
        ["bash", "-c", script],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(("stub_rc", "expected"), [(0, 0), (50, 50), (40, 40), (2, 40)])
def test_the_exit_code_follows_the_comparison(tmp_path: Path, stub_rc: int, expected: int) -> None:
    (tmp_path / "before-abc.json").write_text("{}")
    r = run(f"pf_post() {{ return {stub_rc}; }}\npf_after\npf_finish\necho reached-end", tmp_path)
    assert r.returncode == expected, r.stderr
    assert ("reached-end" in r.stdout) == (expected == 0)


def test_a_missing_reference_is_code_40_not_silence(tmp_path: Path) -> None:
    r = run("pf_post() { return 0; }\npf_after\npf_finish\necho reached-end", tmp_path)
    assert r.returncode == 40
    assert "No se encuentra el informe previo" in r.stderr


def test_a_fresh_install_is_not_compared(tmp_path: Path) -> None:
    r = run("UPDATE=0\npf_post() { return 50; }\npf_after\npf_finish\necho reached-end", tmp_path)
    assert r.returncode == 0
    assert "reached-end" in r.stdout


def test_a_failure_after_the_comparison_does_not_hide_a_50(tmp_path: Path) -> None:
    (tmp_path / "before-abc.json").write_text("{}")
    r = run(
        "set -e\ntrap pf_on_exit EXIT\npf_post() { return 50; }\npf_after\nfalse\necho unreachable",
        tmp_path,
    )
    assert r.returncode == 50, r.stderr
    assert "una etapa posterior falló" in r.stderr
    assert "unreachable" not in r.stdout


def _write_reference(tmp_path: Path, mutate: Any = None) -> str:
    before, _ = atn04_only_pair()
    data = before.to_json()
    if mutate:
        mutate(data)
    (tmp_path / "latest.json").write_text(json.dumps({"report_id": data["report_id"]}))
    (tmp_path / f"before-{data['report_id']}.json").write_text(json.dumps(data))
    return str(data["report_id"])


def _drop_target(d: dict[str, Any]) -> None:
    del d["destinations"][0]["target"]


def _swap_node(d: dict[str, Any]) -> None:
    d["destinations"][0]["node_id"] = 999


def _other_schema(d: dict[str, Any]) -> None:
    d["schema"] = 1


def test_no_latest_or_no_id_or_no_before_stops_with_40(tmp_path: Path) -> None:
    """With the installer's options (pipefail): no file, no id, or an id without its «before»."""
    for files in ({}, {"latest.json": "{}"}, {"latest.json": '{"report_id": "0123456789abcdef"}'}):
        for child in tmp_path.iterdir():
            child.unlink()
        for name, text in files.items():
            (tmp_path / name).write_text(text)
        r = run("set -eo pipefail\npf_accept_latest\necho reached-end", tmp_path)
        assert r.returncode == 40, (files, r.stderr)
        assert "reached-end" not in r.stdout


@pytest.mark.parametrize(
    "mutate",
    [None, _drop_target, _swap_node, _other_schema],
    ids=["legit", "no-target", "node-swapped", "other-schema"],
)
def test_only_a_usable_reference_lets_the_update_go_on(tmp_path: Path, mutate: Any) -> None:
    rid = _write_reference(tmp_path, mutate)
    r = run("set -eo pipefail\npf_accept_latest\necho id=$PF_ACCEPTED_ID", tmp_path)
    if mutate is None:
        assert r.returncode == 0, r.stderr
        assert f"id={rid}" in r.stdout
    else:
        assert r.returncode == 40, r.stderr
        assert f"id={rid}" not in r.stdout


def test_an_empty_or_corrupt_before_is_not_a_reference(tmp_path: Path) -> None:
    for text in ("{}", "not json", ""):
        (tmp_path / "latest.json").write_text('{"report_id": "0123456789abcdef"}')
        (tmp_path / "before-0123456789abcdef.json").write_text(text)
        r = run("set -eo pipefail\npf_accept_latest\necho reached-end", tmp_path)
        assert r.returncode == 40, (text, r.stderr)


RID = "0123456789abcdef"


def _marker(tmp_path: Path, **over: str) -> None:
    fields = {
        "report_id": RID,
        "from_version": "0.18.0",
        "to_version": "0.21.5",
        "kind": "ack",
        "revisions": "0052,about_0001",
    }
    fields.update(over)
    (tmp_path / "inprogress.json").write_text(json.dumps(fields))
    (tmp_path / f"before-{RID}.json").write_text(json.dumps({"report_id": RID}))


def _load(tmp_path: Path, revisions: str = "0052,about_0001") -> subprocess.CompletedProcess[str]:
    body = (
        'OLD_VERSION=0.18.0; VERSION=0.21.5; TARGET="$PF_DIR"; PROJECT=p; '
        f"compose() {{ return 1; }}; pf_db_revisions() {{ echo '{revisions}'; }}\n"
        'pf_load_marker; echo "id=$PF_MARK_ID started=$PF_MARK_STARTED"'
    )
    return run(body, tmp_path)


def test_an_interrupted_update_before_migrating_is_checked_again(tmp_path: Path) -> None:
    """F-02: the database still has the revisions recorded in the marker: nothing was migrated, so
    the accepted report must be verified again (the installer does it in --verify-current)."""
    _marker(tmp_path)
    (tmp_path / f"ack-{RID}.json").write_text(json.dumps({"report_id": RID}))
    r = _load(tmp_path)
    assert r.returncode == 0, r.stderr
    assert f"id={RID} started=0" in r.stdout


def test_an_interrupted_update_after_migrating_keeps_the_original_report(tmp_path: Path) -> None:
    _marker(tmp_path)
    (tmp_path / f"ack-{RID}.json").write_text(json.dumps({"report_id": RID}))
    r = _load(tmp_path, revisions="0053,about_0001")
    assert f"id={RID} started=1" in r.stdout


def test_a_compatible_update_is_resumed_without_any_acceptance_file(tmp_path: Path) -> None:
    """F-03: a compatible update has no ack file; the marker with its «before» resumes it."""
    _marker(tmp_path, kind="compatible")
    r = _load(tmp_path, revisions="0053,about_0001")
    assert f"id={RID} started=1" in r.stdout


@pytest.mark.parametrize("ack", [None, "", "{}", '{"report_id": "ffffffffffffffff"}'])
def test_an_ack_marker_needs_its_acceptance_intact(tmp_path: Path, ack: str | None) -> None:
    _marker(tmp_path)
    if ack is not None:
        (tmp_path / f"ack-{RID}.json").write_text(ack)
    r = _load(tmp_path)
    assert r.returncode == 40, r.stdout
    assert "aceptación" in r.stderr


@pytest.mark.parametrize(
    "over",
    [{"to_version": "0.99.0"}, {"from_version": "0.17.0"}, {"revisions": ""}, {"report_id": "xyz"}],
)
def test_a_marker_for_another_update_or_incomplete_stops_with_40(
    tmp_path: Path, over: dict[str, str]
) -> None:
    _marker(tmp_path)
    (tmp_path / "inprogress.json").write_text(
        json.dumps(
            {
                "report_id": RID,
                "from_version": "0.18.0",
                "to_version": "0.21.5",
                "kind": "compatible",
                "revisions": "0052",
                **over,
            }
        )
    )
    r = _load(tmp_path)
    assert r.returncode == 40, (over, r.stdout, r.stderr)
    assert "id=" not in r.stdout


def test_a_database_that_cannot_be_read_is_indeterminate_not_a_guess(tmp_path: Path) -> None:
    _marker(tmp_path, kind="compatible")
    r = _load(tmp_path, revisions="")
    assert r.returncode == 40
    assert "No se pudo leer la revisión" in r.stderr


def test_a_marker_left_after_the_version_was_written_is_discarded(tmp_path: Path) -> None:
    _marker(tmp_path, kind="compatible")
    body = (
        "OLD_VERSION=0.21.5; VERSION=0.21.5; TARGET=x; PROJECT=p\n"
        "pf_db_revisions() { echo 0053; }\n"
        'pf_load_marker; echo "id=$PF_MARK_ID"'
    )
    r = run(body, tmp_path)
    assert r.returncode == 0
    assert "id=\n" in r.stdout + "\n"
    assert not (tmp_path / "inprogress.json").exists()


def test_a_database_password_is_read_exactly_as_written(tmp_path: Path) -> None:
    """F-10: a quoted password with spaces or '#' must reach the container unchanged."""
    (tmp_path / ".env").write_text(
        "ZTNMS_DB_PASSWORD=\"pa ss#word\"\nZTNMS_DB_USER=ztnms # comment\nZTNMS_DB_NAME='db'\n"
    )
    r = run(
        f'TARGET="{tmp_path}"; echo "[$(env_get_raw ZTNMS_DB_PASSWORD)]'
        '[$(env_get_raw ZTNMS_DB_USER)][$(env_get_raw ZTNMS_DB_NAME)]"',
        tmp_path,
    )
    assert r.stdout.strip() == "[pa ss#word][ztnms][db]"


def test_the_password_never_appears_in_the_arguments_of_the_docker_call() -> None:
    """S-01: ps shows the arguments of every process; the value goes through the environment."""
    text = INSTALL.read_text()
    block = text[text.index("pf_docker() {") : text.index("pf_latest_id()")]
    assert "ZTNMS_DB_PASSWORD=$" not in block.replace('ZTNMS_DB_PASSWORD="$(env_get_raw', "")
    assert "-e ZTNMS_DB_PASSWORD \\" in block  # inherited, no value in the command line


def test_json_output_stays_clean_because_progress_goes_to_stderr(tmp_path: Path) -> None:
    r = run("FORMAT=json; say 'Chequeo previo'; echo '{}'", tmp_path)
    assert r.stdout.strip() == "{}"
    assert "Chequeo previo" in r.stderr
    t = run("FORMAT=text; say 'Chequeo previo'", tmp_path)
    assert "Chequeo previo" in t.stdout
