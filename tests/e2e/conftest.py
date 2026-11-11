"""End-to-end tests against an INSTALLED zt-nms (scripts/test_install.sh, test_upgrade.sh).

They only talk HTTP to ZTNMS_E2E_URL. Run through the scripts, never as part of `make test`.
"""

import os

import pytest


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "/e2e/" in str(item.path):
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(scope="session")
def base_url() -> str:
    url = os.environ.get("ZTNMS_E2E_URL")
    if not url:
        pytest.fail(
            "ZTNMS_E2E_URL is not set: run scripts/test_install.sh or scripts/test_upgrade.sh"
        )
    return url.rstrip("/")
