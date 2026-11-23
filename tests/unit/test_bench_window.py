from datetime import UTC, datetime, timedelta

from scripts.bench_window import BenchmarkWindow


def test_exact_two_rounds_with_offsets_and_half_open_boundary():
    start = datetime(2026, 11, 23, 12, tzinfo=UTC)
    window = BenchmarkWindow(start, 60, 2)

    assert window.previous_slot == start - timedelta(seconds=60)
    assert window.phase(start - timedelta(microseconds=1)) == "warmup"
    assert window.phase(start) == "measurement"
    assert window.phase(window.end) == "drain"

    for offset in range(60):
        first = start + timedelta(seconds=offset)
        second = first + timedelta(seconds=60)
        assert window.round_for(first - timedelta(microseconds=1), offset) is None
        assert window.round_for(first, offset) == 0
        assert window.round_for(second - timedelta(microseconds=1), offset) == 0
        assert window.round_for(second, offset) == 1
        assert window.round_for(window.end - timedelta(microseconds=1), offset) == 1
        assert window.round_for(window.end, offset) is None
        assert window.round_for(second + timedelta(seconds=60), offset) is None
