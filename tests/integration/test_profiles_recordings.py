"""Every `validation` block of every shipped profile, against the lab recordings."""

import pytest

from tests.profile_cases import RECORDINGS, real_catalog
from ztnms.modules.discovery.validate import validate_catalog

CASES = [(p.id, v.recording) for p in real_catalog().profiles for v in p.validation]


def test_huawei_is_covered_by_recordings() -> None:
    huawei = real_catalog().get("huawei-vrp")
    assert huawei is not None
    assert len(huawei.validation) >= 5
    validated = {f.id for f in huawei.families if f.validated}
    assert {"ne8000", "ne40e", "ne05e-ne08e", "s-switch", "ce-switch"} <= validated


@pytest.mark.parametrize(("profile_id", "recording"), CASES)
async def test_profile_validation(profile_id: str, recording: str) -> None:
    if not (RECORDINGS / recording).is_file():
        pytest.fail(f"missing recording {recording}: run `make lab-fetch`")
    results = await validate_catalog(real_catalog(), RECORDINGS)
    (case,) = [r for r in results if r.profile_id == profile_id and r.recording == recording]
    assert case.ok, case.problems
