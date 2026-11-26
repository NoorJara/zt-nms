"""ntfy must not follow redirects: urllib would forward the bearer token to the new host."""

from __future__ import annotations

import http.server
import threading
import urllib.error

import pytest

from ztnms.modules.alerting import notify


def test_ntfy_post_refuses_redirects_and_the_token_never_reaches_the_target() -> None:
    seen: list[str] = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            seen.append(self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return None

    target = http.server.HTTPServer(("127.0.0.1", 0), Target)

    class Source(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/x")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return None

    source = http.server.HTTPServer(("127.0.0.1", 0), Source)
    for srv in (target, source):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # HTTPError is a URLError: Notifier.tick already treats it as a failed send.
        with pytest.raises(urllib.error.HTTPError) as err:
            notify._post(
                f"http://127.0.0.1:{source.server_port}/topic", "b", "t", "high", "tk_secret"
            )
        assert err.value.code == 307
    finally:
        source.shutdown()
        target.shutdown()
    assert seen == []
