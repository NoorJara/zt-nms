"""Manifest of the ``cli`` module: SSH/Telnet engine, read-only (ADR-011, ADR-029, ADR-033).

The engine is a library used by other modules (``topology``); the web CLI (E5) adds its pages here.
"""

from pathlib import Path

from ztnms.core.modules import ModuleKind, ModuleManifest
from ztnms.core.roles import UserRole

_HERE = Path(__file__).resolve().parent

MODULE = ModuleManifest(
    name="cli",
    version="1.0.0",
    description="Motor CLI de solo lectura (SSH/Telnet) con lista cerrada de comandos por perfil.",
    kind=ModuleKind.FEATURE,
    depends_on=("discovery",),
    templates=_HERE / "templates",
    permissions={"cli.run": UserRole.OPERATOR},
)
