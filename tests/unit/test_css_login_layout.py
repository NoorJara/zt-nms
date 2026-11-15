"""The login card sits in ``<main class="page narrow">``: no generic rule may size a bare
``.narrow`` (it once squeezed the whole login to 5em because of an input-width rule)."""

import re
from pathlib import Path

CSS = Path("src/ztnms/web/static/css/app.css").read_text()


def test_no_bare_narrow_rule_sets_a_width() -> None:
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS):
        names = [s.strip() for s in selector.split(",")]
        if ".narrow" in names:
            assert "width:" not in body.replace("max-width:", ""), selector
