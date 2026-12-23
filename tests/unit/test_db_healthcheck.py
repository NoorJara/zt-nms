"""zt-db healthcheck budget: the first start (cluster init, extensions, timescaledb_tune, restart)
can take minutes on a small VM, so the grace lives in ``start_period``; ``retries`` stays small so
a real outage after start-up is flagged quickly."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
HC = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["zt-db"][
    "healthcheck"
]


def _seconds(v: str) -> int:
    return int(v[:-1])


def test_start_period_covers_a_slow_first_initialisation() -> None:
    # a real install needed more than 117 s on a 3.5 GB VM
    assert _seconds(HC["start_period"]) >= 300


def test_outage_after_start_is_flagged_quickly() -> None:
    assert HC["retries"] * (_seconds(HC["interval"]) + _seconds(HC["timeout"])) <= 200
