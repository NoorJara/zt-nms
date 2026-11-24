"""The product image installs only the runtime dependencies: nothing in ``src`` may import a
package that is only in the development group (the assistant's client once imported ``httpx`` and
the API crash-looped in the image while every test passed)."""

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _names(specs: list[str]) -> set[str]:
    return {re.split(r"[<>=!~\[ ;]", s, maxsplit=1)[0].lower().replace("-", "_") for s in specs}


def dev_only_packages() -> set[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    return _names(project["dependency-groups"]["dev"]) - _names(project["project"]["dependencies"])


def offenders(src: Path, forbidden: set[str]) -> list[str]:
    found: list[str] = []
    for path in src.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                tops = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                tops = [node.module.split(".")[0]]
            else:
                continue
            found += [f"{path.name}: {t}" for t in tops if t.lower().replace("-", "_") in forbidden]
    return found


def test_src_does_not_import_development_only_packages() -> None:
    forbidden = dev_only_packages()
    assert (
        "httpx" in forbidden
    )  # the case this guards (change the example if httpx becomes runtime)
    assert offenders(ROOT / "src", forbidden) == []


def test_the_guard_catches_the_original_mistake(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("import httpx\nfrom pytest import fixture\n")
    (tmp_path / "ok.py").write_text("import json\nfrom sqlalchemy import text\n")
    assert offenders(tmp_path, dev_only_packages()) == ["bad.py: httpx", "bad.py: pytest"]
