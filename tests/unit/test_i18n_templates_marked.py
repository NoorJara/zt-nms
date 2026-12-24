"""Guard: a Spanish text typed straight into a template (not inside ``{% trans %}``) is a bug."""

from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import pytest
from jinja2 import Environment, nodes

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from i18n_extract import looks_spanish  # noqa: E402

TEMPLATES = sorted((ROOT / "src" / "ztnms").rglob("templates/**/*.html"))
ENV = Environment(extensions=["jinja2.ext.i18n"])  # noqa: S701 - parse only, nothing is rendered
ENV.install_null_translations()  # type: ignore[attr-defined]
# a few templates carry Spanish on purpose (sample data, examples); keep this list short
ALLOWED: set[str] = set()


def _unmarked(path: Path) -> list[str]:
    tree = ENV.parse(path.read_text(encoding="utf-8"))
    found = []
    for data in tree.find_all(nodes.TemplateData):
        text = re.sub(r"<[^>]*>", " ", data.data)
        text = re.sub(r"<[^>]*$", " ", text)  # a tag cut by a {{ }} inside it
        text = re.sub(r"^[^<]*?\"[^<]*>", " ", text) if re.match(r"^[^<]*=\"", text) else text
        text = re.sub(r"\s+", " ", html.unescape(text)).strip()
        if len(text) > 3 and looks_spanish(text):
            found.append(text[:80])
    return found


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_spanish_text_outside_trans(path: Path) -> None:
    if path.name in ALLOWED:
        pytest.skip("allowed")
    assert _unmarked(path) == []


def test_the_catalog_template_is_current() -> None:
    """``make i18n-extract`` was run: no text is marked in the code and missing from the catalog."""
    import subprocess

    done = subprocess.run(  # noqa: S603 - our own script
        [sys.executable, str(ROOT / "scripts" / "i18n_extract.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert done.returncode == 0, done.stdout + done.stderr
