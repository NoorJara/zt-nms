"""Errors of the CLI engine (no secrets in any message)."""


class CliError(Exception):
    """Connection, login or timeout problem."""


class CliAuthError(CliError):
    """The device rejected the credentials: the only error that moves on to the next set."""
