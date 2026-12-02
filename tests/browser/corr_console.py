# ruff: noqa: E501
"""The console simulator of ``zt-lab-console`` with a TIMED log, for ``scripts/test_correlation_telnet.sh``:
each line it already notes (wake, login, command) gets the time, plus one when the exec prompt carrying
the device's name is sent. It shows the order on the wire: the prompt left before any command arrived."""

import asyncio
import os
import sys
from datetime import UTC, datetime

sys.path.insert(0, "/opt/zt-lab")
import fake_console as fc

_note, _prompt = fc.note, fc.LoggedShell.prompt


def note(port: int, what: str) -> None:
    _note(port, f"{datetime.now(UTC).isoformat(timespec='microseconds')} {what}")


def prompt(self: fc.LoggedShell) -> str:
    text = _prompt(self)
    note(self.port, f"prompt-sent {text!r}")
    return text


DELAY = float(os.environ.get("CMD_DELAY_S", "0"))  # a slow line, so that two requests overlap
_handle = fc.LoggedShell.handle


async def handle(self: fc.LoggedShell, raw: str) -> bool:
    more = await _handle(self, raw)
    await asyncio.sleep(DELAY)
    return more


fc.LoggedShell.handle = handle
fc.note = note
fc.LoggedShell.prompt = prompt
sys.exit(asyncio.run(fc.main()))
