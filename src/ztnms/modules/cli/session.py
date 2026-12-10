"""One read-only CLI session: login, no-paging, guarded commands, prompt/paging handling.

Every line goes through ``core.cli_spec.guard_line`` right before it is written. If the device ever
shows a configuration prompt the session is aborted (``CliRefusedError``): zt-nms never configures.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from ztnms.core.cli_spec import CliRefusedError, CliSpec, build_command, guard_line
from ztnms.modules.cli.errors import CliAuthError, CliError
from ztnms.modules.cli.transport import Transport

MAX_OUTPUT = 5 * 1024 * 1024
# CSI, OSC/DCS-like strings, and any other escape sequence, whole
ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[\]P^_][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[ -/]*[0-~]?"
)
_USER_RE = re.compile(r"(?i)(user ?name|login)\s*:\s*$")
# what a line shows once its session ended (a terminal server keeps the TCP link open)
_ENDED_RE = re.compile(
    r"(?i)((user ?name|login)\s*:\s*$|press (return|enter)[^\n]*$|is now available[^\n]*\s*\Z)"
)
_PASS_RE = re.compile(r"(?i)password\s*:\s*$")
_FAIL_RE = re.compile(
    r"(?i)(permission denied|authentication fail|rejected|login invalid|invalid)[^\n]*$"
)


class CliSession:
    def __init__(
        self,
        transport: Transport,
        spec: CliSpec,
        *,
        command_timeout: float,
        login_timeout: float,
        on_send: Callable[[str], None] | None = None,
    ) -> None:
        self.t = transport
        self.spec = spec
        self.command_timeout = command_timeout
        self.login_timeout = login_timeout
        self.allowed_lines: set[str] = set()
        self._prompt = re.compile(spec.prompt_regex)
        self._config = re.compile(spec.config_prompt_regex)
        self._more = re.compile(spec.more_regex)
        self._on_send = on_send
        self.last_text = ""  # what the device had shown when a read gave up (for the console)
        self.sent_credentials = False  # a user name or a password was written to the device
        self.logged_in = False  # an exec prompt was reached
        self.dropped = False  # the connection broke by itself: that ends nothing on the device

    async def _read_until(self, patterns: list[re.Pattern[str]], wait_s: float) -> tuple[int, str]:
        """Read until one pattern matches the end of the buffer. Answers paging prompts."""
        deadline = time.monotonic() + wait_s
        buf = ""
        while time.monotonic() < deadline:
            try:
                chunk = await self.t.read(min(1.0, max(0.05, deadline - time.monotonic())))
            except EOFError:
                self.dropped = True
                raise CliError("the device closed the connection") from None
            if chunk:
                buf += ANSI.sub("", chunk).replace("\r\n", "\n").replace("\r", "")
                if len(buf) > MAX_OUTPUT:
                    raise CliError("output larger than the limit")
            if self._config.search(buf):
                raise CliRefusedError("the device shows a CONFIGURATION prompt: session closed")
            if self._more.search(buf):
                buf = self._more.sub("", buf)
                await self.t.write(" ")  # only if "no paging" was not accepted by the device
                continue
            for i, pat in enumerate(patterns):
                if pat.search(buf):
                    return i, buf
        self.last_text = buf
        raise CliError(f"no answer within {wait_s:.0f} s")

    async def login(
        self,
        username: str,
        password: str,
        *,
        telnet: bool,
        wake: bool = False,
        on_prompt: Callable[[str], None] | None = None,
        before_send: Callable[[], AbstractAsyncContextManager[None]] | None = None,
    ) -> None:
        """Wait for the exec prompt. SSH is already authenticated; Telnet asks user and password.

        A serial line (SAFE console, ADR-094) says nothing until someone presses Enter: ``wake``
        sends one. ``on_prompt`` sees the text up to the exec prompt BEFORE anything else is sent
        (it may raise to stop the session). The user name and the password are typed INSIDE
        ``before_send()``, which raises to keep them here."""
        sent_password = False
        if wake:
            await self.t.write(self.t.eol)
        for _ in range(4):
            which, _buf = await self._read_until(
                [self._prompt, _PASS_RE, _USER_RE, _FAIL_RE], self.login_timeout
            )
            if which == 0:
                self.logged_in = True
                if on_prompt is not None:
                    on_prompt(_buf)
                break
            # asked again for either after the password went out: rejected, never sent twice
            if which == 3 or (which in (1, 2) and sent_password):
                raise CliAuthError("autenticación rechazada")
            if which == 1 or (which == 2 and telnet):
                held = before_send() if before_send else contextlib.nullcontext()
                # what authorizes it cannot change while held; 5 s bounds a stalled line
                async with held, asyncio.timeout(5):
                    self.sent_credentials = True
                    if which == 2:
                        await self.t.write(username + self.t.eol)
                    else:
                        await self.t.write(password + self.t.eol)  # the only use of it
                        sent_password = True
        else:
            raise CliError("could not log in")
        for line in self.spec.session_setup:
            await self._send(line)

    async def _send(self, line: str) -> str:
        line = guard_line(self.spec, line, self.allowed_lines)
        if self._on_send is not None:
            self._on_send(line)
        await self.t.write(line + self.t.eol)
        _, buf = await self._read_until([self._prompt], self.command_timeout)
        body = self._prompt.sub("", buf)
        lines = body.split("\n")
        if lines and line in lines[0]:
            lines = lines[1:]  # the echo of what we typed
        return "\n".join(lines).strip("\n") + "\n"

    async def run(self, key: str, params: dict[str, str] | None = None) -> str:
        """Run an allowed command by KEY. The only way to send anything but session setup."""
        line = build_command(self.spec, key, params)
        self.allowed_lines.add(line)
        try:
            return await self._send(line)
        finally:
            self.allowed_lines.discard(line)

    async def close(self, settle_s: float = 0.0) -> bool:
        """Send the profile's «quit» and close. With ``settle_s`` (a shared serial line) first wait,
        that long at most, until the line shows the session ended: it closes after our «quit», or it
        offers a new login. ``True`` only when it showed so."""
        ended = False
        try:
            with contextlib.suppress(Exception):  # closing is best effort
                # the only thing sent besides commands: the profile's own «quit», same gate
                await self.t.write(guard_line(self.spec, self.spec.quit, set()) + self.t.eol)
                deadline = time.monotonic() + settle_s
                said = ""
                while time.monotonic() < deadline:
                    try:
                        chunk = await self.t.read(min(0.5, max(0.05, deadline - time.monotonic())))
                    except EOFError:
                        # an end of file after a «quit» that never left proves nothing
                        ended = not (self.dropped or getattr(self.t, "broken", False))
                        break
                    said = (said + ANSI.sub("", chunk).replace("\r", ""))[-2000:]
                    if _ENDED_RE.search(said):
                        ended = True
                        break
        finally:
            await self.t.close()
        return ended
