#!/usr/bin/env python3
"""Compare ZTNMS_MODULES of an ``.env`` with the factory list and print the exact line to use.

    python scripts/check_env.py [--env .env] [--strict]

It only READS the file, and only the ``ZTNMS_MODULES`` line: no other variable is looked at,
printed or logged, and the file is never rewritten (a customised module list is yours; ADR-037).
Run it after an update (``make check-env``) to see which modules of the new version are not enabled.
Exit code: 0 always, unless ``--strict`` and something is missing (then 1).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


def factory_modules() -> list[str]:
    from ztnms.core.config import Settings

    return [m for m in Settings.model_fields["modules"].default.split(",") if m]


def read_modules(env_path: Path) -> str | None:
    """The value of ``ZTNMS_MODULES`` (last uncommented assignment), or ``None`` if not set."""
    value: str | None = None
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*ZTNMS_MODULES\s*=\s*([^#]*)", line)
        if m:
            value = m.group(1).strip().strip("'\"").replace(" ", "")
    return value


def compare(current: str | None, factory: list[str]) -> tuple[list[str], list[str], str]:
    """(missing, extra, recommended line). ``extra`` modules are yours: they are kept."""
    have = [m.strip() for m in (current or "").split(",") if m.strip()]
    missing = [m for m in factory if m not in have]
    extra = [m for m in have if m not in factory]
    wanted = [*factory, *extra]  # factory order first (dependencies), then your own modules
    return missing, extra, "ZTNMS_MODULES=" + ",".join(wanted)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--env", default=".env", help="path of the .env to check (default: ./.env)")
    ap.add_argument("--strict", action="store_true", help="exit 1 when modules are missing")
    args = ap.parse_args(argv)
    path = Path(args.env)
    if not path.is_file():
        print(f"No existe {path}: se usa la lista de fábrica (nada que comparar).")
        return 0
    factory = factory_modules()
    current = read_modules(path)
    if current is None:
        print(f"{path}: ZTNMS_MODULES no está definido; se usa la lista de fábrica:")
        print("  " + "ZTNMS_MODULES=" + ",".join(factory))
        return 0
    missing, extra, line = compare(current, factory)
    if not missing:
        print(f"{path}: ZTNMS_MODULES incluye todos los módulos de esta versión. OK")
        if extra:
            print(f"  (módulos propios que se conservan: {', '.join(extra)})")
        return 0
    print(f"{path}: faltan módulos de esta versión: {', '.join(missing)}")
    if extra:
        print(f"  (módulos propios que se conservan: {', '.join(extra)})")
    print("Línea recomendada (cópiela en su .env; este comando no lo modifica):")
    print("  " + line)
    print("Después: make migrate && make up   (instalación: docker compose up -d)")
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
