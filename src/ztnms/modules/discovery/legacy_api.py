"""Read the inventory of a live Zabbix or PRTG through its API (M14), read-only.

Both fetchers return the SAME shape as the saved exports that ``legacy_import.parse`` already
understands, so a live import and an offline one go through one conversion. Only read calls are
made (Zabbix ``host.get`` / ``item.get``; PRTG ``table.json``). The token is used for the request
and never stored, logged or returned. The caller decides who may run this: it makes a network
request to an address the operator typed, so it is for administrators and refuses link-local and
unspecified addresses. HTTP redirects are refused (they would bypass that check and carry the
token).
"""

from __future__ import annotations

import asyncio
import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit

MAX_HOSTS = 500
MAX_ITEMS = 5000
TIMEOUT_S = 30.0

# (method, url, body or None, headers, timeout) -> (status, parsed JSON)
Http = Callable[[str, str, bytes | None, dict[str, str], float], tuple[int, Any]]


class LegacyApiError(RuntimeError):
    """The source did not answer, refused the token or answered something unexpected."""


def _blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Addresses that are never a monitoring server (loopback and private ranges are allowed:
    the legitimate source is an internal host)."""
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_link_local or ip.is_unspecified or ip.is_multicast


def base_url(raw: str) -> str:
    """``scheme://host[:port][/prefix]`` of the monitoring system, or an error."""
    url = urlsplit(raw.strip())
    if url.scheme not in ("http", "https") or not url.hostname:
        raise LegacyApiError("La dirección debe ser http(s)://servidor[:puerto].")
    if url.username or url.password or url.query or url.fragment:
        raise LegacyApiError("La dirección no debe llevar usuario, consulta ni fragmento.")
    try:
        ip = ipaddress.ip_address(url.hostname)
    except ValueError:
        ip = None  # a name: checked against what it resolves to when the request is made
    if ip is not None and _blocked(ip):
        raise LegacyApiError("Esa dirección no es un servidor de monitoreo válido.")
    return f"{url.scheme}://{url.netloc}{url.path.rstrip('/')}"


_getaddrinfo = socket.getaddrinfo  # indirection so tests can resolve names without a network


def _resolve_checked(host: str, port: int) -> str:
    """Resolve ``host`` once and return an address that is safe to connect to.

    EVERY address the name resolves to must pass (a name with one public and one link-local
    record is refused), and the caller connects to the returned address itself, so a second
    lookup (DNS rebinding) cannot change the destination after the check.
    """
    try:
        infos = _getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise LegacyApiError("no se pudo resolver el nombre del servidor") from None
    found: list[str] = []
    for info in infos:
        text = str(info[4][0]).split("%", 1)[0]  # drop an IPv6 zone id
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            raise LegacyApiError("el nombre del servidor resolvió a algo no válido") from None
        if _blocked(ip):
            raise LegacyApiError("Esa dirección no es un servidor de monitoreo válido.")
        found.append(text)
    if not found:
        raise LegacyApiError("no se pudo resolver el nombre del servidor")
    return found[0]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: it would skip the destination checks of ``base_url`` and urllib
    would forward the request headers, token included, to the new host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class _PinnedHTTP(http.client.HTTPConnection):
    """Connects to the already validated address; ``Host`` still carries the name."""

    pin = ""

    def connect(self) -> None:
        self.sock = socket.create_connection((self.pin, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Same for TLS: the certificate is checked against the NAME, not the pinned address."""

    pin = ""

    def connect(self) -> None:
        sock = socket.create_connection((self.pin, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)  # type: ignore[attr-defined]


class _HttpPin(urllib.request.HTTPHandler):
    def __init__(self, pin: str) -> None:
        super().__init__()
        self._pin = pin

    def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        pin = self._pin

        class Conn(_PinnedHTTP):
            pass

        Conn.pin = pin
        return self.do_open(Conn, req)


class _HttpsPin(urllib.request.HTTPSHandler):
    def __init__(self, pin: str) -> None:
        super().__init__()
        self._pin = pin

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        pin = self._pin

        class Conn(_PinnedHTTPS):
            pass

        Conn.pin = pin
        return self.do_open(Conn, req, context=self._context)  # type: ignore[attr-defined]


def _urllib(
    method: str, url: str, body: bytes | None, headers: dict[str, str], timeout: float
) -> tuple[int, Any]:
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    pin = _resolve_checked(parts.hostname or "", port)
    # No proxy: the destination check assumes this host connects directly to the pinned address.
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.ProxyHandler({}), _HttpPin(pin), _HttpsPin(pin)
    )
    request = urllib.request.Request(url, data=body, method=method, headers=headers)  # noqa: S310
    try:
        with opener.open(request, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read(8_000_000) or b"null")
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise LegacyApiError("el servidor respondió con una redirección; no se sigue") from None
        return exc.code, None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise LegacyApiError(f"el servidor no responde ({type(exc).__name__})") from None


async def _call(
    http: Http, method: str, url: str, body: bytes | None, headers: dict[str, str]
) -> Any:
    status, data = await asyncio.to_thread(http, method, url, body, headers, TIMEOUT_S)
    if status in (401, 403):
        raise LegacyApiError("el servidor rechazó la credencial")
    if status != 200 or data is None:
        raise LegacyApiError(f"el servidor respondió {status}")
    return data


# --- Zabbix ---------------------------------------------------------------------------------------


async def _zabbix_rpc(
    http: Http, endpoint: str, token: str, method: str, params: dict[str, Any]
) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    headers = {"Content-Type": "application/json-rpc", "Authorization": f"Bearer {token}"}
    data = await _call(http, "POST", endpoint, body, headers)
    if not isinstance(data, dict) or "result" not in data:
        detail = (data or {}).get("error", {}).get("data", "") if isinstance(data, dict) else ""
        raise LegacyApiError(f"Zabbix rechazó {method}: {str(detail)[:120]}")
    return data["result"]


async def fetch_zabbix(url: str, token: str, *, http: Http | None = None) -> dict[str, Any]:
    """``{"zabbix_export": {"hosts": [...]}}`` from the API with an API token (Zabbix 6.4+)."""
    call = http or _urllib
    endpoint = f"{base_url(url)}/api_jsonrpc.php"
    hosts = await _zabbix_rpc(
        call, endpoint, token, "host.get",
        {
            "output": ["hostid", "host", "name"],
            "selectInterfaces": ["ip", "type", "useip", "main"],
            "selectParentTemplates": ["templateid"],
            "limit": MAX_HOSTS + 1,
        },
    )  # fmt: skip
    if not isinstance(hosts, list) or len(hosts) > MAX_HOSTS:
        raise LegacyApiError(f"Zabbix devolvió más de {MAX_HOSTS} hosts: acote la consulta.")
    items = await _zabbix_rpc(
        call, endpoint, token, "item.get",
        {
            "output": ["name", "key_", "type", "snmp_oid", "delay", "hostid"],
            "hostids": [h["hostid"] for h in hosts],
            "selectTriggers": ["expression"],
            "limit": MAX_ITEMS + 1,
        },
    )  # fmt: skip
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise LegacyApiError(f"Zabbix devolvió más de {MAX_ITEMS} ítems: acote la consulta.")
    by_host: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        by_host.setdefault(str(item.get("hostid")), []).append(
            {
                "name": item.get("name"),
                "key": item.get("key_"),
                "type": str(item.get("type")),
                "snmp_oid": item.get("snmp_oid"),
                "delay": item.get("delay"),
                "triggers": [{"expression": t.get("expression")} for t in item.get("triggers", [])],
            }
        )
    return {
        "zabbix_export": {
            "hosts": [
                {
                    "host": h.get("host"),
                    "name": h.get("name"),
                    "interfaces": [
                        {
                            "ip": i.get("ip"),
                            "type": str(i.get("type")),
                            "useip": str(i.get("useip", "1")),
                            "default": str(i.get("main", "0")),
                        }
                        for i in h.get("interfaces", [])
                    ],
                    "templates": [
                        {"templateid": t.get("templateid")} for t in h.get("parentTemplates", [])
                    ],
                    "items": by_host.get(str(h.get("hostid")), []),
                }
                for h in hosts
            ]
        }
    }


# --- PRTG -----------------------------------------------------------------------------------------


async def fetch_prtg(url: str, token: str, *, http: Http | None = None) -> dict[str, Any]:
    """``{"devices": [...], "sensors": [...]}`` from PRTG's API v1 with an API token."""
    call = http or _urllib
    root = base_url(url)
    auth = f"apitoken={quote(token, safe='')}"

    async def table(content: str, columns: str, cap: int) -> list[dict[str, Any]]:
        endpoint = (
            f"{root}/api/table.json?content={content}&columns={columns}&count={cap + 1}&{auth}"
        )
        data = await _call(call, "GET", endpoint, None, {"Accept": "application/json"})
        rows = data.get(content) if isinstance(data, dict) else None
        if not isinstance(rows, list) or len(rows) > cap:
            raise LegacyApiError(
                f"PRTG devolvió más de {cap} filas de {content}: acote la consulta."
            )
        return rows

    return {
        "devices": await table("devices", "objid,device,host", MAX_HOSTS),
        "sensors": await table("sensors", "objid,sensor,type,intervalx,parentid", MAX_ITEMS),
    }
