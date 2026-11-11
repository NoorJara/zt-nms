import io
import json
import logging

from ztnms.core.logging import REDACTED, configure_logging, get_logger


def _lines(buf: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in buf.getvalue().splitlines() if line.strip()]


def test_emits_json_with_role_and_level() -> None:
    buf = io.StringIO()
    configure_logging("INFO", role="poller", stream=buf)
    get_logger("t").info("node_polled", node_id=7)
    (rec,) = _lines(buf)
    assert rec["event"] == "node_polled"
    assert rec["node_id"] == 7
    assert rec["role"] == "poller"
    assert rec["level"] == "info"
    assert "timestamp" in rec


def test_level_filter() -> None:
    buf = io.StringIO()
    configure_logging("WARNING", stream=buf)
    log = get_logger()
    log.info("hidden")
    log.warning("shown")
    assert [r["event"] for r in _lines(buf)] == ["shown"]


def test_secrets_are_redacted_including_nested() -> None:
    buf = io.StringIO()
    configure_logging("INFO", stream=buf)
    get_logger().info(
        "credential_added",
        community="public-secret",
        db_password="pw",
        snmp={"version": "v3", "auth_key": "ak", "priv_key": "pk", "user": "ops"},
    )
    (rec,) = _lines(buf)
    raw = buf.getvalue()
    for leaked in ("public-secret", '"pw"', '"ak"', '"pk"'):
        assert leaked not in raw
    assert rec["community"] == REDACTED
    assert rec["snmp"] == {
        "version": "v3",
        "auth_key": REDACTED,
        "priv_key": REDACTED,
        "user": "ops",
    }


def test_stdlib_logging_is_json() -> None:
    buf = io.StringIO()
    configure_logging("INFO", stream=buf)
    logging.getLogger("sqlalchemy.engine").warning("from stdlib")
    (rec,) = _lines(buf)
    assert rec["event"] == "from stdlib"
    assert rec["level"] == "warning"
