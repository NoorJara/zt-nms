"""Command line entry point: ``ztnms <command>`` (also the container entry point)."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ztnms.core.config import get_settings
from ztnms.core.logging import configure_logging, get_logger
from ztnms.core.modules import ModuleLoadError, load_modules


def cmd_migrate(_args: argparse.Namespace) -> int:
    from ztnms.core.migrations import upgrade

    settings = get_settings()
    modules = load_modules(settings.module_names)
    branches = upgrade(settings, modules)
    get_logger("ztnms.migrate").info("migrations_applied", branches=branches)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ztnms", description="zt-nms command line")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "migrate", help="apply migrations of the core and the active modules"
    ).set_defaults(func=cmd_migrate)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, role=settings.role.value)
    try:
        code: int = args.func(args)
    except ModuleLoadError as exc:
        get_logger("ztnms").error("module_load_failed", error=str(exc))
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
