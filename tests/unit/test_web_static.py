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
    web = Path(ztnms.web.__file__).parent
    modules = web.parent / "modules"
    found = [*(web / "templates").rglob("*.html"), *modules.glob("*/templates/**/*.html")]
    assert any("modules" in str(f) for f in found), "module templates are not being checked"
    for tpl in found:
        text = tpl.read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), tpl
        assert "<style" not in text, tpl
        assert " style=" not in text, tpl
        assert not re.search(r"\son[a-z]+=", text), f"inline event handler in {tpl}"


def test_topology_side_panel_scrolls_and_can_be_enlarged() -> None:
    """The LLDP panel never cuts the list: it scrolls, wraps long names and can be enlarged."""
    css = (Path(__file__).parents[2] / "src/ztnms/web/static/css/app.css").read_text()
    rule = next(line for line in css.splitlines() if line.startswith(".topo-detail {"))
    block = css[css.index(rule) :].split("}", 1)[0]
    assert "overflow: auto" in block
    assert "resize: vertical" in block
    assert "overflow-wrap: anywhere" in block
    assert "calc(100vh" in block
