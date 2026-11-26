"""Live Zabbix and PRTG readers (M14): read-only calls, saved-export shape, safe addresses."""

from __future__ import annotations

import json
from typing import Any

import pytest

from ztnms.modules.discovery import legacy_api, legacy_import

TOKEN = "tok-secreto-0123456789"


def zabbix_http(seen: list[dict[str, Any]]) -> legacy_api.Http:
    def http(
        method: str, url: str, body: bytes | None, headers: dict[str, str], timeout: float
    ) -> tuple[int, Any]:
        rpc = json.loads(body or b"{}")
        seen.append({"method": method, "url": url, "rpc": rpc, "headers": headers})
        if rpc["method"] == "host.get":
            return 200, {"result": [
                {"hostid": "10", "host": "zbx-a", "name": "Zabbix A",
                 "interfaces": [{"ip": "198.18.211.1", "type": "2", "useip": "1", "main": "1"}],
                 "parentTemplates": [{"templateid": "1"}]},
            ]}  # fmt: skip
        return 200, {"result": [
            {"hostid": "10", "name": "Uptime", "key_": "fixture.uptime", "type": "20",
             "snmp_oid": "1.3.6.1.2.1.1.3.0", "delay": "1m",
             "triggers": [{"expression": "last(/zbx-a/fixture.uptime)<10"}]},
        ]}  # fmt: skip

    return http


async def test_zabbix_reader_makes_only_read_calls_and_feeds_the_same_parser() -> None:
    seen: list[dict[str, Any]] = []
    payload = await legacy_api.fetch_zabbix(
        "https://zbx.example.test/", TOKEN, http=zabbix_http(seen)
    )
    assert [c["rpc"]["method"] for c in seen] == ["host.get", "item.get"]  # nothing else, ever
    assert all(c["url"] == "https://zbx.example.test/api_jsonrpc.php" for c in seen)
    assert all(c["headers"]["Authorization"] == f"Bearer {TOKEN}" for c in seen)
    assert TOKEN not in json.dumps([c["rpc"] for c in seen])  # the token is only a header
    rows, _ = legacy_import.parse("zabbix", payload)
    assert [(r.reference, r.ip, r.status) for r in rows] == [("zbx-a", "198.18.211.1", "ready")]
    item = rows[0].items[0]
    assert (item.oid, item.interval_s, item.thresholds) == ("1.3.6.1.2.1.1.3.0", 60, ["< 10"])


async def test_prtg_reader_builds_devices_and_sensors() -> None:
    urls: list[str] = []

    def http(
        method: str, url: str, body: bytes | None, headers: dict[str, str], timeout: float
    ) -> tuple[int, Any]:
        urls.append(url)
        assert method == "GET"
        if "content=devices" in url:
            return 200, {"devices": [{"objid": "1", "device": "prtg-a", "host": "198.18.211.2"}]}
        return 200, {"sensors": [
            {"objid": "9", "sensor": "Ping", "type": "ping", "intervalx_raw": 60, "parentid": "1"}
        ]}  # fmt: skip

    payload = await legacy_api.fetch_prtg("http://prtg.example.test:8080", TOKEN, http=http)
    assert all("/api/table.json?" in u and "content=" in u for u in urls)
    rows, _ = legacy_import.parse("prtg", payload)
    assert (rows[0].name, rows[0].ip, len(rows[0].items)) == ("prtg-a", "198.18.211.2", 1)
    assert rows[0].items[0].interval_s == 60


@pytest.mark.parametrize("status", [401, 403])
async def test_a_rejected_token_is_reported_without_the_token(status: int) -> None:
    with pytest.raises(legacy_api.LegacyApiError, match="credencial") as err:
        await legacy_api.fetch_zabbix(
            "https://zbx.example.test", TOKEN, http=lambda *_a: (status, None)
        )
    assert TOKEN not in str(err.value)


async def test_an_rpc_error_and_oversized_answers_are_refused() -> None:
    with pytest.raises(legacy_api.LegacyApiError, match="rechazó"):
        await legacy_api.fetch_zabbix(
            "https://zbx.example.test", TOKEN,
            http=lambda *_a: (200, {"error": {"data": "No permissions"}}),
        )  # fmt: skip
    many = [{"hostid": str(i), "host": f"h{i}"} for i in range(legacy_api.MAX_HOSTS + 1)]
    with pytest.raises(legacy_api.LegacyApiError, match="más de"):
        await legacy_api.fetch_zabbix(
            "https://zbx.example.test", TOKEN, http=lambda *_a: (200, {"result": many})
        )


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://zbx.example.test",
        "https://user:pw@zbx.example.test",
        "https://zbx.example.test/?x=1",
        "http://169.254.169.254",  # a cloud metadata address is never a monitoring server
        "http://0.0.0.0",
        "zbx.example.test",
    ],
)
def test_unsafe_addresses_are_refused(bad: str) -> None:
    with pytest.raises(legacy_api.LegacyApiError):
        legacy_api.base_url(bad)


def test_a_normal_address_keeps_its_prefix() -> None:
    assert (
        legacy_api.base_url("https://nms.example.test/zabbix/") == "https://nms.example.test/zabbix"
    )
    assert legacy_api.base_url("http://10.0.0.5:8080") == "http://10.0.0.5:8080"


def test_redirects_are_refused_and_the_token_never_reaches_the_target() -> None:
    """A 302 from the source must not be followed (it would skip the destination checks)."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[str] = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: object) -> None:
            return None

    target = HTTPServer(("127.0.0.1", 0), Target)

    class Source(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/x")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return None

    source = HTTPServer(("127.0.0.1", 0), Source)
    for srv in (target, source):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(legacy_api.LegacyApiError, match="redirección"):
            legacy_api._urllib(
                "GET",
                f"http://127.0.0.1:{source.server_port}/a",
                None,
                {"Authorization": "Bearer secret-token"},
                5.0,
            )
    finally:
        source.shutdown()
        target.shutdown()
    assert seen == []


def _fake_dns(monkeypatch: pytest.MonkeyPatch, answers: dict[str, list[list[str]]]) -> list[str]:
    """Replace the resolver: each lookup of a name pops the next list of addresses."""
    calls: list[str] = []

    def fake(host: str, port: int, **_: Any) -> list[Any]:
        calls.append(host)
        ips = answers[host].pop(0) if len(answers[host]) > 1 else answers[host][0]
        return [(2, 1, 6, "", (ip, port)) for ip in ips]

    monkeypatch.setattr(legacy_api, "_getaddrinfo", fake)
    return calls


@pytest.mark.parametrize(
    "ips",
    [
        ["169.254.169.254"],
        ["10.1.1.1", "169.254.169.254"],  # one good record does not excuse a bad one
        ["0.0.0.0"],  # noqa: S104 - the blocked address under test
        ["224.0.0.1"],
        ["::ffff:169.254.169.254"],  # IPv4-mapped IPv6
        ["fe80::1"],
    ],
)
def test_a_name_resolving_to_a_blocked_address_is_refused_before_connecting(
    monkeypatch: pytest.MonkeyPatch, ips: list[str]
) -> None:
    _fake_dns(monkeypatch, {"zabbix.corp.test": [ips]})
    with pytest.raises(legacy_api.LegacyApiError, match="no es un servidor"):
        legacy_api._urllib("GET", "http://zabbix.corp.test:9/x", None, {}, 2.0)


def test_unresolvable_names_fail_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any, **__: Any) -> list[Any]:
        raise OSError("no such host")

    monkeypatch.setattr(legacy_api, "_getaddrinfo", boom)
    with pytest.raises(legacy_api.LegacyApiError, match="resolver"):
        legacy_api._urllib("GET", "http://nope.test/x", None, {}, 2.0)


def test_the_connection_is_pinned_to_the_validated_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS rebinding: the name later resolves to link-local, but the request must go to the
    address that passed the check, with the name still in ``Host``."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[str] = []

    class Srv(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get("Host", ""))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok": true}')

        def log_message(self, *args: object) -> None:
            return None

    srv = HTTPServer(("127.0.0.1", 0), Srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    calls = _fake_dns(monkeypatch, {"zabbix.corp.test": [["127.0.0.1"], ["169.254.169.254"]]})
    try:
        status, data = legacy_api._urllib(
            "GET", f"http://zabbix.corp.test:{srv.server_port}/x", None, {}, 5.0
        )
    finally:
        srv.shutdown()
    assert (status, data) == (200, {"ok": True})
    assert seen == [f"zabbix.corp.test:{srv.server_port}"]
    assert calls == ["zabbix.corp.test"]  # resolved once: the connection reuses that answer


def test_literal_blocked_addresses_still_fail_in_base_url() -> None:
    for raw in ("http://169.254.169.254/", "http://0.0.0.0/", "http://[::ffff:169.254.1.1]/"):
        with pytest.raises(legacy_api.LegacyApiError):
            legacy_api.base_url(raw)
    assert legacy_api.base_url("http://127.0.0.1:8080/zabbix/") == "http://127.0.0.1:8080/zabbix"
