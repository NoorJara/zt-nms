"""The installer a published image carries: same files as the offline bundle, without images."""

import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).parents[2]
IMAGE = "registry.example/owner/zt-nms:9.9.9"
SH = shutil.which("sh") or "/bin/sh"
SHA256SUM = shutil.which("sha256sum") or "/usr/bin/sha256sum"


def test_the_kit_names_the_image_to_pull(tmp_path: Path) -> None:
    out = tmp_path / "kit.tar"
    command = [SH, str(ROOT / "packaging/make-kit.sh"), str(ROOT), "9.9.9", IMAGE, str(out)]
    subprocess.run(command, check=True)  # noqa: S603 - our own script and arguments
    with tarfile.open(out) as tar:
        tar.extractall(tmp_path, filter="data")
    kit = tmp_path / "zt-nms-9.9.9"
    compose = (kit / "docker-compose.yml").read_text()
    assert f"image: {IMAGE}" in compose
    assert "ZTNMS_VERSION:-dev" not in compose
    assert (kit / "images/APP_IMAGE").read_text().strip() == IMAGE
    assert (kit / "images/DB_IMAGE").read_text().startswith("timescale/")
    assert {"install.sh", ".env.example", "INSTALL.md", "VERSION"} <= {
        p.name for p in kit.iterdir()
    }
    assert not (kit / ".env").exists()
    subprocess.run([SHA256SUM, "--quiet", "-c", "SHA256SUMS"], cwd=kit, check=True)  # noqa: S603


def test_the_build_context_never_lists_the_environment_file() -> None:
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    rules = [x for x in lines if x and not x.startswith("#")]
    assert rules[0] == "*"  # everything is left out unless listed
    allowed = [x for x in rules if x.startswith("!")]
    assert set(allowed) == {  # anything new in the context must be added here on purpose
        "!pyproject.toml", "!uv.lock", "!src/", "!profiles/", "!validations/", "!alerts/",
        "!mibs/ietf/", "!docker-compose.yml", "!.env.example", "!docs/INSTALL.md",
        "!packaging/make-kit.sh", "!packaging/install.sh", "!packaging/zt-backup.sh",
        "!packaging/zt-restore.sh",
    }  # fmt: skip
