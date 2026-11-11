"""Validate every profile against its test recordings (the ``validation`` blocks of the YAML).

    python -m ztnms.modules.discovery.validate [profiles_dir] [recordings_dir]

Adding a vendor/model = a YAML profile + a recording; this checks it without touching any code.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

from ztnms.modules.discovery.fingerprint import Fingerprint, fingerprint
from ztnms.modules.discovery.profiles import Catalog, default_profiles_dir, load_catalog
from ztnms.modules.discovery.recording import RecordingAgent


@dataclass(frozen=True, slots=True)
class CaseResult:
    profile_id: str
    recording: str
    ok: bool
    problems: tuple[str, ...]
    result: Fingerprint | None


async def validate_catalog(catalog: Catalog, recordings: Path) -> list[CaseResult]:
    results: list[CaseResult] = []
    for profile in catalog.profiles:
        for case in profile.validation:
            path = recordings / case.recording
            if not path.is_file():
                results.append(
                    CaseResult(
                        profile.id, case.recording, False, (f"recording not found: {path}",), None
                    )
                )
                continue
            fp = await fingerprint(RecordingAgent(path), catalog)
            got = fp.as_dict()
            problems = []
            if fp.profile_id != profile.id:
                problems.append(f"profile_id: got {fp.profile_id!r}, expected {profile.id!r}")
            for key, expected in case.expect.items():
                if key not in got:
                    problems.append(f"{key}: unknown field")
                elif got[key] != expected:
                    problems.append(f"{key}: got {got[key]!r}, expected {expected!r}")
            results.append(
                CaseResult(profile.id, case.recording, not problems, tuple(problems), fp)
            )
    return results


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    profiles = Path(args[0]) if args else default_profiles_dir()
    recordings = Path(args[1]) if len(args) > 1 else Path("lab/recordings")
    catalog = load_catalog(profiles)
    results = asyncio.run(validate_catalog(catalog, recordings))
    for r in results:
        status = "OK  " if r.ok else "FAIL"
        print(f"{status} {r.profile_id:24} {r.recording}")
        for problem in r.problems:
            print(f"       {problem}")
    without = [p.id for p in catalog.profiles if not p.validation]
    ok = sum(r.ok for r in results)
    print(f"\n{ok}/{len(results)} cases OK; profiles without recordings: {without}")
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
