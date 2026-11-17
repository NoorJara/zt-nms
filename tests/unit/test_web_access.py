# ruff: noqa: S104
"""Audit #4: web access. A fresh install can bind the web to the management interface or sit behind
an HTTPS proxy; an existing installation's .env is never touched by the installer."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALL = (ROOT / "packaging/install.sh").read_text(encoding="utf-8")
BLOCK = INSTALL.split("# BEGIN web-access")[1].split("# END web-access")[0]


def _render(tmp_path: Path, bind: str, proxy: int) -> tuple[int, dict[str, str], str]:
    env = tmp_path / ".env"
    env.write_text((ROOT / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
    script = (
        'die() { echo "ERR: $*" >&2; exit 1; }\n'
        f'WEB_BIND="{bind}"\nHTTPS_PROXY={proxy}\n{BLOCK}\nweb_access_env "{env}"\n'
    )
    run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=False)  # noqa: S603, S607
    values = dict(
        re.findall(
            r"^(ZTNMS_WEB_BIND|ZTNMS_WEB_HTTPS)=(\S*)", env.read_text(encoding="utf-8"), re.M
        )
    )
    return run.returncode, values, run.stderr


def test_default_fresh_install_is_unchanged(tmp_path: Path) -> None:
    code, values, _ = _render(tmp_path, "", 0)
    assert code == 0
    assert values == {"ZTNMS_WEB_BIND": "0.0.0.0", "ZTNMS_WEB_HTTPS": "false"}


def test_management_interface_only_binds_without_https(tmp_path: Path) -> None:
    code, values, _ = _render(tmp_path, "10.20.0.5", 0)
    assert code == 0
    assert values == {"ZTNMS_WEB_BIND": "10.20.0.5", "ZTNMS_WEB_HTTPS": "false"}


def test_https_proxy_binds_to_loopback_and_marks_the_cookie_secure(tmp_path: Path) -> None:
    code, values, _ = _render(tmp_path, "", 1)
    assert code == 0
    assert values == {"ZTNMS_WEB_BIND": "127.0.0.1", "ZTNMS_WEB_HTTPS": "true"}
    code, values, _ = _render(tmp_path, "10.20.0.5", 1)  # the proxy lives on another host
    assert values == {"ZTNMS_WEB_BIND": "10.20.0.5", "ZTNMS_WEB_HTTPS": "true"}


def test_a_bad_bind_is_refused(tmp_path: Path) -> None:
    code, _, err = _render(tmp_path, "mi-servidor", 0)
    assert code != 0
    assert "IPv4" in err


def test_the_installer_only_changes_web_access_on_a_fresh_install() -> None:
    calls = [m.start() for m in re.finditer(r'^\s*web_access_env "', INSTALL, re.M)]
    assert len(calls) == 1  # one call...
    fresh = INSTALL.index("if [[ $UPDATE -eq 0 ]]; then")
    other = INSTALL.index("\nelse\n  # Add keys introduced by this version")
    assert fresh < calls[0] < other  # ...inside the fresh-install branch, never the update one
