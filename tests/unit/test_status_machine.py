"""Node reachability state machine (ADR-033 D1)."""

from ztnms.modules.discovery.status import next_status

DAY = 86400 * 100


def step(**kw: object):  # type: ignore[no-untyped-def]
    base = {
        "previous": "up", "fail_count": 0, "answered": True, "ticks": DAY,
        "previous_ticks": DAY - 30000, "stage_failed": False,
    }  # fmt: skip
    return next_status(**{**base, **kw})  # type: ignore[arg-type]


def test_answering_node_is_up() -> None:
    assert step().status == "up"


def test_one_lost_check_keeps_the_state_two_warn() -> None:
    first = step(answered=False, ticks=None)
    assert (first.status, first.fail_count) == ("up", 1)
    second = step(answered=False, ticks=None, fail_count=1)
    assert (second.status, second.fail_count) == ("warning", 2)
    assert step(previous="down", fail_count=2).status == "up"  # it came back


def test_reboot_and_failed_stage_are_warnings() -> None:
    assert step(ticks=1000, previous_ticks=DAY).reason == "reinicio reciente"
    assert step(ticks=DAY, previous_ticks=DAY + 500).status == "warning"  # counter went backwards
    assert step(stage_failed=True).status == "warning"
    assert step(ticks=90 * 100, previous_ticks=None).status == "warning"  # just booted


def test_explicit_credentials_do_not_extend_a_timeout_streak() -> None:
    from ztnms.modules.snmp.client import ErrorKind

    result = step(answered=False, fail_count=6, failure_kind=ErrorKind.AUTH_FAILURE)
    assert (result.status, result.fail_count) == ("warning", 0)
    assert result.reason == "acceso SNMP rechazado"
    timeout = step(answered=False, fail_count=result.fail_count, failure_kind=ErrorKind.TIMEOUT)
    assert timeout.fail_count == 1
    assert step(previous="warning", fail_count=1).status == "up"
