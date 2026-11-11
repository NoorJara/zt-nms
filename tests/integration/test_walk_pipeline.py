"""collect_walk.sh -> walk2snmprec.py -> anonymize_walk.py against the LAB (never real networks),
and the anonymized recording still fingerprints as the same device."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.profile_cases import real_catalog
from tests.walk_tools import TOOLS, load
from ztnms.modules.discovery.fingerprint import fingerprint
from ztnms.modules.discovery.recording import RecordingAgent

w2s = load("walk2snmprec")
anon = load("anonymize_walk")


def _collect(tmp: Path, host: str, env: dict[str, str], *args: str) -> Path:
    out = tmp / "node"
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(  # noqa: S603 - our own script, lab address
        [
            bash,
            str(TOOLS / "collect_walk.sh"),
            "--host",
            host,
            "--out",
            str(out),
            "--pause",
            "0",
            "--timeout",
            "2",
            "--branch-limit",
            "60",
            *args,
        ],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return out


@pytest.mark.parametrize(
    ("host", "env", "args", "expected"),
    [
        ("172.31.10.11", {"ZTW_COMMUNITY": "zt-huawei-ne8000"}, (), ("huawei-vrp", "ne8000")),
        (
            "172.31.10.21",
            {"ZTW_AUTH_PASS": "zt-lab-auth-512", "ZTW_PRIV_PASS": "zt-lab-priv-256"},
            (
                "-v",
                "3",
                "--user",
                "ztv3-sha512-aes256",
                "--level",
                "authPriv",
                "--auth",
                "SHA-512",
                "--priv",
                "AES-256",
            ),
            ("raisecom-ros", None),
        ),
    ],
    ids=["v2c-huawei", "v3-raisecom"],
)
async def test_collect_convert_anonymize_fingerprint(
    tmp_path: Path,
    host: str,
    env: dict[str, str],
    args: tuple[str, ...],
    expected: tuple[str, str | None],
) -> None:
    out = _collect(tmp_path, host, env, *args)
    walk = out.with_suffix(".walk").read_text()
    meta = out.with_suffix(".meta").read_text()
    assert "1.3.6.1.2.1.1.2.0" in walk
    assert host not in meta  # no target address in the metadata
    for secret in env.values():
        assert secret not in walk
        assert secret not in meta
    assert "lldpRemote" in meta
    assert "bgpPeers" in meta

    records = w2s.convert(walk.splitlines(keepends=True))
    snmprec = tmp_path / "node.snmprec"
    snmprec.write_text("\n".join(records) + "\n")
    anonymized = tmp_path / "real" / "node.snmprec"
    code = anon.main(
        [
            str(snmprec),
            "-o",
            str(anonymized),
            "--map",
            str(tmp_path / "map.json"),
            *(f"--secret={s}" for s in env.values()),
        ]
    )
    assert code == 0

    fp = await fingerprint(RecordingAgent(anonymized), real_catalog())
    assert (fp.profile_id, fp.family) == expected
