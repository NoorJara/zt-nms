"""`make check-env` (scripts/check_env.py): compares ZTNMS_MODULES and never writes."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "check_env.py"
spec = importlib.util.spec_from_file_location("check_env", SCRIPT)
assert spec is not None
assert spec.loader is not None
check_env = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_env)

FACTORY = ["about", "snmp", "discovery", "alerting"]


def test_compare_reports_missing_and_keeps_own_modules() -> None:
    missing, extra, line = check_env.compare("about,snmp,mine", FACTORY)
    assert missing == ["discovery", "alerting"]
    assert extra == ["mine"]
    assert line == "ZTNMS_MODULES=about,snmp,discovery,alerting,mine"  # factory order, yours last
    assert check_env.compare("about,snmp,discovery,alerting", FACTORY)[0] == []
    assert (
        check_env.compare("alerting, about ,snmp,discovery", FACTORY)[0] == []
    )  # order/space free
    assert check_env.compare(None, FACTORY)[0] == FACTORY


def test_factory_list_is_the_settings_default() -> None:
    from ztnms.core.config import Settings

    assert ",".join(check_env.factory_modules()) == Settings.model_fields["modules"].default
    example = (Path(__file__).parents[2] / ".env.example").read_text()
    line = next(x for x in example.splitlines() if x.startswith("ZTNMS_MODULES="))
    assert (
        check_env.compare(line.split("=", 1)[1].split("#")[0].strip(), check_env.factory_modules())[
            0
        ]
        == []
    )


def test_reads_only_the_modules_line_and_never_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    body = (
        "ZTNMS_SECRET_KEY=do-not-print-me\n"
        "ZTNMS_DB_PASSWORD=also-secret\n"
        "# ZTNMS_MODULES=about\n"
        "ZTNMS_MODULES=about,snmp  # old\n"
    )
    env.write_text(body)
    code = check_env.main(["--env", str(env)])
    out = capsys.readouterr().out
    assert code == 0
    assert "faltan módulos" in out
    assert "ZTNMS_MODULES=about,snmp,discovery" in out  # the exact line to paste
    assert "do-not-print-me" not in out
    assert "also-secret" not in out
    assert env.read_text() == body  # untouched
    assert check_env.main(["--env", str(env), "--strict"]) == 1


def test_ok_and_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    env = tmp_path / ".env"
    env.write_text("ZTNMS_MODULES=" + ",".join(check_env.factory_modules()) + ",extra\n")
    assert check_env.main(["--env", str(env), "--strict"]) == 0
    out = capsys.readouterr().out
    assert "OK" in out
    assert "extra" in out
    assert check_env.main(["--env", str(tmp_path / "nope")]) == 0
    assert "No existe" in capsys.readouterr().out
    env.write_text("ZTNMS_OTHER=1\n")
    assert check_env.main(["--env", str(env)]) == 0
    assert "no está definido" in capsys.readouterr().out
