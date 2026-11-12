"""Thresholds of the validator: ``validations/optics.yaml`` (data, not code)."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class PowerLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    degraded_below: float
    down_below: float
    degraded_above: float
    down_above: float


class OpticalPower(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rx: PowerLimits
    tx: PowerLimits


class Load(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cpu_warn_percent: float = 85
    mem_warn_percent: float = 90


class Errors(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sample_seconds: float = Field(default=3.0, ge=0, le=30)


class Live(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_items_per_node: int = Field(default=400, ge=10)
    parallel_nodes: int = Field(default=5, ge=1, le=50)
    deadline_seconds: float = Field(default=30.0, gt=0)


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    optical_power: OpticalPower
    load: Load = Load()
    errors: Errors = Errors()
    live: Live = Live()


def default_dir() -> Path:
    """ZTNMS_VALIDATIONS_DIR, else the repository's validations/ (development), else the image."""
    env = os.environ.get("ZTNMS_VALIDATIONS_DIR")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[4] / "validations"
    return repo if repo.is_dir() else Path("/opt/ztnms/validations")


def load_limits(directory: Path | None = None) -> Limits:
    path = (directory or default_dir()) / "optics.yaml"
    return Limits.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
