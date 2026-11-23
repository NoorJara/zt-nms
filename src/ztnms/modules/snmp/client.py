"""Async SNMP v2c/v3 client on pysnmp 7 (read-only: GET, GETBULK, bounded walks).

Errors are classified (timeout, unknown user, wrong key, decryption error...) from pysnmp's error
indication *classes*, never from message text, so the UI can tell the operator what is wrong.
Secrets never appear in logs or exceptions.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pysnmp.carrier.asyncio.dgram.udp import UdpAsyncioTransport
from pysnmp.entity.rfc3413.cmdgen import GetCommandGenerator
from pysnmp.hlapi.v3arch.asyncio import (
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    bulk_walk_cmd,
    get_cmd,
    usmAesBlumenthalCfb192Protocol,
    usmAesBlumenthalCfb256Protocol,
    usmAesCfb128Protocol,
    usmAesCfb192Protocol,
    usmAesCfb256Protocol,
    usmHMAC128SHA224AuthProtocol,
    usmHMAC192SHA256AuthProtocol,
    usmHMAC256SHA384AuthProtocol,
    usmHMAC384SHA512AuthProtocol,
    usmHMACSHAAuthProtocol,
)
from pysnmp.hlapi.v3arch.asyncio.lcd import CommandGeneratorLcdConfigurator
from pysnmp.proto import errind, rfc1902, rfc1905

from ztnms.core.inventory import AuthProtocol, PrivProtocol, SecurityLevel, SnmpProfile, SnmpVersion

AUTH_PROTOCOLS = {
    AuthProtocol.SHA: usmHMACSHAAuthProtocol,
    AuthProtocol.SHA224: usmHMAC128SHA224AuthProtocol,
    AuthProtocol.SHA256: usmHMAC192SHA256AuthProtocol,
    AuthProtocol.SHA384: usmHMAC256SHA384AuthProtocol,
    AuthProtocol.SHA512: usmHMAC384SHA512AuthProtocol,
}
PRIV_PROTOCOLS = {
    PrivProtocol.AES128: usmAesCfb128Protocol,
    PrivProtocol.AES192: usmAesBlumenthalCfb192Protocol,
    PrivProtocol.AES256: usmAesBlumenthalCfb256Protocol,
    PrivProtocol.AES192C: usmAesCfb192Protocol,  # Reeder key extension
    PrivProtocol.AES256C: usmAesCfb256Protocol,
}

SNMP_PORT = 161
_NUMERIC_OID = re.compile(r"[0-9]+(?:\.[0-9]+)+")
_GET_CONFIG = CommandGeneratorLcdConfigurator()


class ErrorKind(StrEnum):
    TIMEOUT = "timeout"
    UNKNOWN_USER = "unknown_user"
    AUTH_FAILURE = "auth_failure"  # wrong auth key / protocol (wrong digest)
    DECRYPTION = "decryption"  # wrong priv key / protocol / AES variant
    SECURITY_LEVEL = "security_level"  # user does not support the requested level
    TIME_WINDOW = "time_window"
    NO_ACCESS = "no_access"  # VACM refused (view/context)
    PROTOCOL = "protocol"  # malformed/unsupported response
    ERROR_STATUS = "error_status"  # agent answered with an SNMP error-status
    OTHER = "other"


# Spanish, operator-facing explanations.
ERROR_MESSAGES = {
    ErrorKind.TIMEOUT: (
        "Sin respuesta: el equipo no contestó (IP, puerto, ACL, comunidad v2c o usuario v3)."
    ),
    ErrorKind.UNKNOWN_USER: "El equipo no conoce ese usuario SNMPv3.",
    ErrorKind.AUTH_FAILURE: (
        "Falló la autenticación: clave o protocolo de autenticación incorrectos."
    ),
    ErrorKind.DECRYPTION: (
        "Falló el descifrado: clave o protocolo de privacidad incorrectos "
        "(con AES-192/256 pruebe la otra variante: estándar o '-C')."
    ),
    ErrorKind.SECURITY_LEVEL: "El usuario no admite ese nivel de seguridad (noAuth/auth/priv).",
    ErrorKind.TIME_WINDOW: "Fuera de la ventana de tiempo SNMPv3 (reloj/engine del equipo).",
    ErrorKind.NO_ACCESS: "El equipo rechazó el acceso (vista o contexto no permitido).",
    ErrorKind.PROTOCOL: "Respuesta SNMP inválida o no soportada.",
    ErrorKind.ERROR_STATUS: "El equipo respondió con un error SNMP.",
    ErrorKind.OTHER: "Error SNMP.",
}

_KIND_BY_CLASS: list[tuple[type, ErrorKind]] = [
    (errind.RequestTimedOut, ErrorKind.TIMEOUT),
    (errind.UnknownUserName, ErrorKind.UNKNOWN_USER),
    (errind.UnknownSecurityName, ErrorKind.UNKNOWN_USER),
    (errind.WrongDigest, ErrorKind.AUTH_FAILURE),
    (errind.AuthenticationFailure, ErrorKind.AUTH_FAILURE),
    (errind.AuthenticationError, ErrorKind.AUTH_FAILURE),
    (errind.DecryptionError, ErrorKind.DECRYPTION),
    (errind.UnsupportedSecurityLevel, ErrorKind.SECURITY_LEVEL),
    (errind.NotInTimeWindow, ErrorKind.TIME_WINDOW),
    (errind.NoSuchContext, ErrorKind.NO_ACCESS),
    (errind.NotInView, ErrorKind.NO_ACCESS),
    (errind.NoAccessEntry, ErrorKind.NO_ACCESS),
    (errind.ParseError, ErrorKind.PROTOCOL),
    (errind.UnsupportedPDUtype, ErrorKind.PROTOCOL),
]


class SnmpError(Exception):
    def __init__(self, kind: ErrorKind, detail: str = "") -> None:
        self.kind = kind
        self.detail = detail  # library text, safe (never contains secrets)
        super().__init__(f"{kind.value}: {detail}" if detail else kind.value)

    @property
    def message(self) -> str:
        return ERROR_MESSAGES[self.kind]


def classify(error_indication: Any) -> ErrorKind:
    for cls, kind in _KIND_BY_CLASS:
        if isinstance(error_indication, cls):
            return kind
    return ErrorKind.OTHER


def auth_data(profile: SnmpProfile) -> CommunityData | UsmUserData:
    """pysnmp authentication object for a profile."""
    if profile.version is SnmpVersion.V2C:
        return CommunityData(profile.community or "", mpModel=1)
    level = profile.security_level or SecurityLevel.NO_AUTH_NO_PRIV
    kwargs: dict[str, Any] = {}
    auth_key = priv_key = None
    if level is not SecurityLevel.NO_AUTH_NO_PRIV:
        kwargs["authProtocol"] = AUTH_PROTOCOLS[profile.auth_protocol or AuthProtocol.SHA]
        auth_key = profile.auth_key
    if level is SecurityLevel.AUTH_PRIV:
        kwargs["privProtocol"] = PRIV_PROTOCOLS[profile.priv_protocol or PrivProtocol.AES128]
        priv_key = profile.priv_key
    return UsmUserData(profile.username or "", auth_key, priv_key, **kwargs)


def to_python(value: Any) -> str | int | None:
    """Convert a pysnmp value: None for noSuch*/endOfMib, int for numbers, str otherwise."""
    if isinstance(value, rfc1905.NoSuchObject | rfc1905.NoSuchInstance | rfc1905.EndOfMibView):
        return None
    if isinstance(value, rfc1902.ObjectIdentifier):
        return str(value)
    # IpAddress subclasses OctetString: check it first.
    if isinstance(value, rfc1902.IpAddress):
        return ".".join(str(b) for b in value.asOctets())
    if isinstance(value, rfc1902.OctetString):
        raw: bytes = bytes(value.asOctets())
        try:
            text: str = raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.hex(":")
        printable = all(ch.isprintable() or ch in "\r\n\t" for ch in text)
        return text if printable else raw.hex(":")
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value.prettyPrint())  # pragma: no cover - exotic types


@dataclass(frozen=True, slots=True)
class WalkResult:
    rows: list[tuple[str, str | int | None]]
    pdus: int
    complete: bool  # False when stopped by the PDU or time budget


@dataclass(slots=True)
class SnmpTiming:
    """Job-local timing at the SNMP engine boundary. No PDU contents are retained."""

    client_ms: float = 0.0
    prepare_ms: float = 0.0
    network_wait_ms: float = 0.0
    response_ms: float = 0.0
    dispatches: int = 0
    target_ms: float = 0.0
    transport_open_ms: float = 0.0
    udp_dispatch_ms: float = 0.0
    udp_wait_ms: float = 0.0
    udp_sends: int = 0
    udp_receives: int = 0
    first_udp_at: float | None = None
    last_datagram_at: float | None = None
    finished_at: float | None = None
    sent_at: float | None = None
    received_at: float | None = None

    def observe(self, _engine: Any, event: str, _values: Any, _context: Any) -> None:
        now = time.monotonic()
        if event == "rfc3412.sendPdu":
            self.dispatches += 1
            self.received_at = None
            if self.sent_at is None:
                self.sent_at = now
        else:
            self.received_at = now

    def finish(self, started: float, finished: float) -> None:
        self.finished_at = finished
        sent = self.sent_at if self.sent_at is not None else finished
        received = self.received_at if self.received_at is not None else finished
        self.prepare_ms += (sent - started) * 1000
        self.network_wait_ms += (received - sent) * 1000
        self.response_ms += (finished - received) * 1000
        if self.first_udp_at is not None:
            self.udp_dispatch_ms += (self.first_udp_at - sent) * 1000
            udp_end = self.last_datagram_at if self.last_datagram_at is not None else finished
            self.udp_wait_ms += (udp_end - self.first_udp_at) * 1000


class _ObservedSocket:
    def __init__(self, transport: Any, timing: SnmpTiming) -> None:
        self.transport = transport
        self.timing = timing

    def __getattr__(self, name: str) -> Any:
        return getattr(self.transport, name)

    def sendto(self, data: bytes, addr: Any = None) -> None:
        self.timing.udp_sends += 1
        if self.timing.first_udp_at is None:
            self.timing.first_udp_at = time.monotonic()
        self.timing.last_datagram_at = None
        self.transport.sendto(data, addr)


class _ObservedUdp(UdpAsyncioTransport):  # type: ignore[misc]
    def __init__(self, timing: SnmpTiming) -> None:
        super().__init__()
        self.timing = timing
        self.opened_at = time.monotonic()

    def connection_made(self, transport: Any) -> None:
        self.timing.transport_open_ms += (time.monotonic() - self.opened_at) * 1000
        super().connection_made(_ObservedSocket(transport, self.timing))

    def datagram_received(self, datagram: bytes, transport_address: Any) -> None:
        self.timing.udp_receives += 1
        self.timing.last_datagram_at = time.monotonic()
        super().datagram_received(datagram, transport_address)


class _ObservedTarget(UdpTransportTarget):  # type: ignore[misc]
    def __init__(self, *args: Any, timing: SnmpTiming, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.timing = timing

    def open_client_mode(self) -> Any:
        self.transport = _ObservedUdp(self.timing).open_client_mode(self.iface)
        return self.transport


class SnmpClient:
    """One client per node operation. Holds its own SnmpEngine (v3 USM state is per engine)."""

    def __init__(
        self,
        host: str,
        profile: SnmpProfile,
        *,
        port: int = SNMP_PORT,
        timeout: float = 3.0,
        retries: int = 1,
        timing: SnmpTiming | None = None,
    ) -> None:
        started = time.monotonic() if timing else None
        self.host = host
        self.port = port
        self.profile = profile
        self.timeout = timeout
        self.retries = retries
        self._engine = SnmpEngine()
        self._auth = auth_data(profile)
        self._context = ContextData(contextName=profile.context_name or "")
        self._timing = timing
        self.reusable = True
        if timing is not None and started is not None:
            self._engine.observer.register_observer(
                timing.observe, "rfc3412.sendPdu", "rfc3412.receiveMessage:response"
            )
            timing.client_ms += (time.monotonic() - started) * 1000

    def __repr__(self) -> str:
        version = self.profile.version.value
        return f"SnmpClient({self.host}:{self.port}, {version}, profile={self.profile.name!r})"

    async def __aenter__(self) -> SnmpClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._engine.close_dispatcher()

    async def _target(self) -> UdpTransportTarget:
        timing = self._timing
        address = (self.host, self.port)
        if timing is None:
            return await UdpTransportTarget.create(
                address, timeout=self.timeout, retries=self.retries
            )
        started = time.monotonic()
        try:
            return await _ObservedTarget.create(
                address, timeout=self.timeout, retries=self.retries, timing=timing
            )
        finally:
            timing.target_ms += (time.monotonic() - started) * 1000

    async def get(self, oids: Sequence[str]) -> dict[str, str | int | None]:
        """GET several OIDs in one PDU. Missing objects map to None."""
        try:
            return await self._timed_get(oids)
        except BaseException:
            self.reusable = False
            raise

    @property
    def timing(self) -> SnmpTiming | None:
        return self._timing

    async def _timed_get(self, oids: Sequence[str]) -> dict[str, str | int | None]:
        timing = self._timing
        if timing is None:
            return await self._get(oids)
        timing.sent_at = timing.received_at = None
        timing.first_udp_at = timing.last_datagram_at = None
        started = time.monotonic()
        try:
            return await self._get(oids)
        finally:
            timing.finish(started, time.monotonic())

    async def _get(self, oids: Sequence[str]) -> dict[str, str | int | None]:
        target = await self._target()
        if (
            self.profile.version == SnmpVersion.V2C
            and oids
            and all(_NUMERIC_OID.fullmatch(oid) for oid in oids)
        ):
            result = await self._get_numeric(target, oids)
        else:
            result = await get_cmd(
                self._engine,
                self._auth,
                target,
                self._context,
                *(ObjectType(ObjectIdentity(oid)) for oid in oids),
                lookupMib=False,
            )
        err_ind, err_status, err_index, var_binds = result
        if err_ind:
            raise SnmpError(classify(err_ind), str(err_ind))
        if err_status:
            raise SnmpError(
                ErrorKind.ERROR_STATUS, f"{err_status.prettyPrint()} at {int(err_index)}"
            )
        return {str(name): to_python(value) for name, value in var_binds}

    async def _get_numeric(self, target: UdpTransportTarget, oids: Sequence[str]) -> Any:
        # Polling uses numeric OIDs already resolved by discovery. Passing wire
        # varbinds avoids starting a MIB compiler for every fresh engine.
        address, _params = _GET_CONFIG.configure(
            self._engine, self._auth, target, self._context.contextName
        )
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()

        def completed(
            _engine: Any,
            _handle: Any,
            error: Any,
            status: Any,
            index: Any,
            bindings: Any,
            _context: Any,
        ) -> None:
            if not future.done():
                future.set_result((error, status, index, bindings))

        GetCommandGenerator().send_varbinds(
            self._engine,
            address,
            self._context.contextEngineId,
            self._context.contextName,
            tuple((rfc1902.ObjectName(oid), rfc1905.unSpecified) for oid in oids),
            completed,
            None,
        )
        return await future

    async def walk(
        self,
        root: str,
        *,
        max_pdus: int = 50,
        max_seconds: float = 20.0,
        max_repetitions: int = 25,
    ) -> WalkResult:
        """Bounded GETBULK walk of a subtree: stops at the end of the subtree or at a budget."""
        rows: list[tuple[str, str | int | None]] = []
        pdus = 0
        deadline = time.monotonic() + max_seconds
        iterator = bulk_walk_cmd(
            self._engine,
            self._auth,
            await self._target(),
            self._context,
            0,
            max_repetitions,
            ObjectType(ObjectIdentity(root)),
            lexicographicMode=False,
            lookupMib=False,
        )
        complete = True
        async for err_ind, err_status, err_index, var_binds in iterator:
            pdus += 1
            if err_ind:
                raise SnmpError(classify(err_ind), str(err_ind))
            if err_status:
                raise SnmpError(
                    ErrorKind.ERROR_STATUS, f"{err_status.prettyPrint()} at {int(err_index)}"
                )
            rows.extend((str(name), to_python(value)) for name, value in var_binds)
            if pdus >= max_pdus or time.monotonic() >= deadline:
                complete = False
                break
        return WalkResult(rows=rows, pdus=pdus, complete=complete)
