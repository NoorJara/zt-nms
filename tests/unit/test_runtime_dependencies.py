"""Everything src/ imports from outside the standard library must be a declared product dependency.

A local venv has the lab and dev groups installed, so a missing runtime dependency only shows up in
the clean install of the bundle (it did, with asyncssh in M5): this test catches it earlier."""

import ast
import re
import sys
import tomllib
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Imported directly but delivered by a declared dependency (not listed on their own).
TRANSITIVE = {"starlette": "fastapi", "pydantic": "fastapi", "sqlalchemy": "sqlalchemy"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_imports_of_src_are_declared_dependencies() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    declared = {_norm(re.split(r"[\[<>=!~ ;]", d, maxsplit=1)[0]) for d in project["dependencies"]}
    dist_of = packages_distributions()
    missing: dict[str, set[str]] = {}
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
                if isinstance(node, ast.ImportFrom) and node.level == 0
                else []
            )
            for full in names:
                top = full.split(".")[0]
                if not top or top in sys.stdlib_module_names or top == "ztnms":
                    continue
                dists = {_norm(d) for d in dist_of.get(top, [])}
                if not dists & declared and TRANSITIVE.get(top) not in declared:
                    missing.setdefault(top, set()).add(str(path.relative_to(ROOT)))
    assert not missing, f"imported but not in [project].dependencies: {missing}"
