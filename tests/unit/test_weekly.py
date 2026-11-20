from datetime import UTC, datetime

import pytest

from ztnms.core import weekly


def test_overnight_belongs_to_opening_day_in_local_timezone() -> None:
    schedule = weekly.parse("5 22:00-06:00 America/Santiago")
    assert schedule is not None
    before = datetime(2026, 1, 24, 0, 59, tzinfo=UTC)
    opening = datetime(2026, 1, 24, 1, tzinfo=UTC)
    assert not schedule.allows(before)
    assert schedule.next_open(before) == opening
    assert schedule.allows(opening)
    assert schedule.allows(datetime(2026, 1, 24, 8, 59, tzinfo=UTC))
    assert not schedule.allows(datetime(2026, 1, 24, 9, 0, tzinfo=UTC))


def test_spring_forward_skips_nonexistent_local_window() -> None:
    schedule = weekly.parse("7 02:15-02:45 America/New_York")
    assert schedule is not None
    spring = datetime(2026, 3, 8, 6, tzinfo=UTC)
    assert schedule.next_open(spring) == datetime(2026, 3, 15, 6, 15, tzinfo=UTC)


def test_fall_back_allows_both_observations_of_local_hour() -> None:
    schedule = weekly.parse("7 01:15-01:45 America/New_York")
    assert schedule is not None
    assert schedule.allows(datetime(2026, 11, 1, 5, 30, tzinfo=UTC))
    assert schedule.allows(datetime(2026, 11, 1, 6, 30, tzinfo=UTC))


@pytest.mark.parametrize(
    "bad",
    [
        "8 22:00-06:00 UTC",
        "1 22:00-22:00 UTC",
        "1 25:00-06:00 UTC",
        "1 22:00-06:00 Atlantis/Nowhere",
    ],
)
def test_invalid_window(bad: str) -> None:
    with pytest.raises(ValueError, match="Use días"):
        weekly.parse(bad)
