"""Counter rates (wrap 32/64, reset, reboot) and scaling, checked against known values."""

from ztnms.core.series_enums import state_name
from ztnms.modules.poller.interpret import Prev, counter_rate, scaled


def test_first_sample_only_sets_the_baseline() -> None:
    rate, prev = counter_rate(None, 1000, 0.0, 100, 64)
    assert rate is None
    assert prev == Prev(1000, 0.0, 100)


def test_plain_rate() -> None:
    _, p = counter_rate(None, 1000, 0.0, 100, 64)
    rate, p2 = counter_rate(p, 7000, 60.0, 6100, 64)
    assert rate == 100.0  # 6000 octets in 60 s
    assert p2.raw == 7000


def test_32_bit_counter_wraps() -> None:
    p = Prev(2**32 - 1000, 0.0, 10)
    rate, _ = counter_rate(p, 5000, 60.0, 6010, 32)
    assert rate == 100.0  # (5000 + 1000) / 60


def test_64_bit_decrease_is_a_reset_not_a_wrap() -> None:
    p = Prev(5_000_000, 0.0, 10)
    rate, new = counter_rate(p, 100, 60.0, 6010, 64)
    assert rate is None
    assert new.raw == 100  # the baseline restarts, the next sample works


def test_reboot_discards_the_sample_even_if_the_counter_grew() -> None:
    p = Prev(1000, 0.0, 500_000)
    rate, new = counter_rate(p, 9_999_999, 60.0, 1200, 32)  # uptime went backwards
    assert rate is None
    assert new.uptime == 1200


def test_no_time_elapsed_or_absurd_rate_is_discarded() -> None:
    p = Prev(0, 10.0, None)
    assert counter_rate(p, 5, 10.0, None, 64)[0] is None
    assert counter_rate(p, 10**15, 11.0, None, 64)[0] is None


def test_no_uptime_available_still_works() -> None:
    p = Prev(100, 0.0, None)
    assert counter_rate(p, 700, 60.0, None, 64)[0] == 10.0


def test_scaling_and_invalid_markers() -> None:
    attrs = {"scale": 0.01, "invalid": [2147483647, -2147483648]}
    assert scaled(attrs, -520) == -5.2
    assert scaled(attrs, 2147483647) is None  # "no module" marker
    assert scaled(attrs, None) is None
    assert scaled({}, "37") == 37.0
    milli = {"scale_from": {"scale": 8, "precision": 0}}  # milli units
    assert scaled(milli, 2500) == 2.5
    centi = {"scale_from": {"scale": 9, "precision": 2}}
    assert scaled(centi, 4075) == 40.75


def test_state_names() -> None:
    assert state_name("if.oper_status", 1) == "up"
    assert state_name("bgp.peer_state", 6) == "established"
    assert state_name("unknown.metric", 3) == "3"


def test_a_non_finite_reading_is_no_data_and_does_not_raise() -> None:
    """A4-04: «nan», «inf» or an overflow from a device used to raise out of the whole job."""
    from ztnms.modules.poller.interpret import scaled

    for raw in ("nan", "inf", "-inf", "1e999", float("nan"), float("inf")):
        assert scaled({}, raw) is None
    assert scaled({"scale": 1e308}, "1e10") is None  # a huge scale cannot overflow into inf
    assert scaled({}, "12.5") == 12.5
    assert scaled({"scale": 0.001}, 2500) == 2.5
