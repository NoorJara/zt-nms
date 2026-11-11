"""Shared paths for profile tests."""

from functools import lru_cache
from pathlib import Path

from ztnms.modules.discovery.profiles import Catalog, load_catalog

ROOT = Path(__file__).resolve().parents[1]
PROFILES = ROOT / "profiles"
RECORDINGS = ROOT / "lab" / "recordings"


@lru_cache(maxsize=1)
def real_catalog() -> Catalog:
    return load_catalog(PROFILES)
