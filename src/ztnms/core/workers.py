"""Background tasks of the core itself (role ``worker``), run next to the module workers.

Each entry is a :class:`WorkerSpec`; the CLI starts them with a shared session factory and bus.
"""

from __future__ import annotations

from ztnms.core.modules import WorkerSpec

CORE_MODULE = "core"


def core_workers() -> tuple[WorkerSpec, ...]:
    """Core tasks (documents extraction, audit retention...), registered as they are added."""
    return ()
