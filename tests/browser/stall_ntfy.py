"""A throwaway ntfy server: prints one JSON line per message it receives."""

import json
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        print(
            json.dumps(
                {"at": datetime.now(UTC).isoformat(), "path": self.path,
                 "title": self.headers.get("Title"), "priority": self.headers.get("Priority"),
                 "body": body},
                ensure_ascii=False,
            ),
            flush=True,
        )  # fmt: skip
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()  # noqa: S104 - test container
