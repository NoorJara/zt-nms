"""Vendored frontend assets must match the hashes recorded in VENDOR.md."""

import hashlib
import re
from pathlib import Path

import ztnms.web

VENDOR = Path(ztnms.web.__file__).parent / "static" / "vendor"


def test_vendored_assets_match_recorded_hashes() -> None:
    table = (VENDOR / "VENDOR.md").read_text()
    rows = re.findall(r"\| `([^`]+)` \|.*\| `([0-9a-f]{64})` \|", table)
    assert rows, "no assets listed in VENDOR.md"
    listed = {name for name, _ in rows}
    on_disk = {p.name for p in VENDOR.iterdir() if p.suffix in {".js", ".css"}}
    assert listed == on_disk
    for name, digest in rows:
        assert hashlib.sha256((VENDOR / name).read_bytes()).hexdigest() == digest, name


def test_templates_have_no_inline_scripts_or_styles() -> None:
    """The CSP forbids inline scripts/styles; keep templates compatible with it."""
    templates = Path(ztnms.web.__file__).parent / "templates"
    for tpl in templates.rglob("*.html"):
        text = tpl.read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), tpl.name
        assert "<style" not in text, tpl.name
        assert " style=" not in text, tpl.name
