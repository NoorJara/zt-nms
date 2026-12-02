"""Errors of the CLI engine (no secrets in any message)."""


class CliError(Exception):
    """Connection, login or timeout problem."""


class CliAuthError(CliError):
    """The device rejected the credentials: the only error that moves on to the next set."""


class CliHostKeyError(CliError):
    """The device's SSH identity is not verified (unknown key) or is not the verified one (changed
    key). Raised BEFORE the authentication: no credential was sent. It is NOT an authentication
    error, so the next credential set is never tried."""

    def __init__(self, kind: str, message: str, event: object | None = None) -> None:
        super().__init__(message)
        self.kind = kind  # unknown | changed | unstable
        self.event = event  # a ztnms.core.ssh_hostkeys.HostKeyEvent


class ConsoleIdentityError(CliError):
    """The serial line answered, but not as the node it is registered for (ADR-094). Nothing was
    sent after the prompt was seen, and no value is shown."""

    def __init__(self, message: str, seen: str = "") -> None:
        super().__init__(message)
        self.seen = seen  # the prompt that was seen (cleaned, short)
