"""Regression tests with REAL anonymized walks (lab/recordings/real/, not versioned).

lab/recordings/real/cases.yaml lists, for each anonymized walk, what zt-nms must detect:

    - recording: huawei-atn910-sitio3.snmprec
      expect: {profile_id: huawei-vrp, family: atn, model: ATN 910C-B, os_version: "8.180"}

On a machine without real walks the test is reported as SKIPPED with the reason (never silently).
"""

from pathlib import Path

import pytest
import yaml

from tests.profile_cases import RECORDINGS, real_catalog
from ztnms.modules.discovery.fingerprint import fingerprint
from ztnms.modules.discovery.recording import RecordingAgent

REAL = RECORDINGS / "real"
CASES_FILE = REAL / "cases.yaml"


def _cases() -> list[dict[str, object]]:
    if not CASES_FILE.is_file():
        return []
    data = yaml.safe_load(CASES_FILE.read_text(encoding="utf-8")) or []
    assert isinstance(data, list), "cases.yaml must be a list"
    return data


CASES = _cases()


@pytest.mark.skipif(
    not CASES, reason="no real walks on this machine (lab/recordings/real/cases.yaml)"
)
@pytest.mark.parametrize("case", CASES, ids=[str(c.get("recording")) for c in CASES])
async def test_real_walk(case: dict[str, object]) -> None:
    path = REAL / str(case["recording"])
    assert path.is_file(), f"missing {path}"
    fp = (await fingerprint(RecordingAgent(Path(path)), real_catalog())).as_dict()
    expect = case.get("expect") or {}
    assert isinstance(expect, dict)
    problems = {k: (fp.get(k), v) for k, v in expect.items() if fp.get(k) != v}
    assert not problems, f"got/expected: {problems}"
