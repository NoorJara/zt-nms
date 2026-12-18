"""Full disk and failed backups are told (audit 2026-12-18)."""

import pytest

from ztnms.modules.selfhealth import health

GOOD = {
    "disk_free_pct": 40.0,
    "disk_free_bytes": 9e10,
    "backup_service": 1.0,
    "backup_age_h": 5.0,
    "backup_failed": 0.0,
    "backup_unwritable": 0.0,
}


def test_a_healthy_server_is_ok() -> None:
    assert health.judge("storage", GOOD) == ("ok", [])


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"disk_free_pct": 4.0}, "degraded"),
        ({"disk_free_pct": 15.0}, "warning"),
        ({"backup_service": 0.0}, "degraded"),
        ({"backup_failed": 1.0}, "degraded"),
        ({"backup_unwritable": 1.0}, "degraded"),
        ({"backup_age_h": 50.0}, "degraded"),
        ({"backup_age_h": -1.0}, "ok"),  # a new installation, before its first night
        ({"backup_age_h": -1.0, "installed_h": 48.0}, "degraded"),
        ({"backup_service": -1.0, "installed_h": 48.0, "backup_required": 1.0}, "degraded"),
        ({"backup_disk_free_pct": 3.0}, "degraded"),
        ({"backup_service": -1.0, "backup_age_h": -1.0}, "ok"),  # no backup service here
    ],
)
def test_each_problem_is_judged(change: dict[str, float], status: str) -> None:
    assert health.judge("storage", {**GOOD, **change})[0] == status
