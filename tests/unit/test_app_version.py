"""The web version: release builds show theirs, development builds say where they come from."""

from __future__ import annotations

from importlib.metadata import version

import pytest

from ztnms.web.app import app_version


def test_a_development_image_shows_the_release_it_is_built_from(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZTNMS_IMAGE_VERSION", "dev")
    assert app_version() == f"dev ({version('ztnms')})"


def test_a_release_image_shows_its_own_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZTNMS_IMAGE_VERSION", "0.14.0")
    assert app_version() == "0.14.0"


def test_without_a_baked_version_the_package_version_is_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ZTNMS_IMAGE_VERSION", raising=False)
    assert app_version() == version("ztnms")
