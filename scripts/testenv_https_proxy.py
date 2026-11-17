# ruff: noqa: S108, S104, SIM115
"""A minimal TLS reverse proxy for the installation test (stdlib + the image's own cryptography):
https://0.0.0.0:8443 -> http://127.0.0.1:8480, adding X-Forwarded-Proto.
Test aid only, never shipped."""

import datetime
import http.client
import http.server
import ssl
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

UPSTREAM = ("127.0.0.1", 8480)
HOP = {"connection", "keep-alive", "transfer-encoding", "upgrade", "te", "trailers"}


def make_cert(cert: str, key: str, ip: str) -> None:
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "zt-test-proxy")])
    now = datetime.datetime.now(datetime.UTC)
    c = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(k.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(k, hashes.SHA256())
    )
    open(cert, "wb").write(c.public_bytes(serialization.Encoding.PEM))
    open(key, "wb").write(
        k.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _forward(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["X-Forwarded-Proto"] = "https"
        up = http.client.HTTPConnection(*UPSTREAM, timeout=30)
        up.request(self.command, self.path, body or None, headers)
        r = up.getresponse()
        data = r.read()
        self.send_response(r.status)
        for k, v in r.getheaders():  # getheaders keeps every Set-Cookie
            if k.lower() not in HOP | {"content-length"}:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _forward  # noqa: N815


if __name__ == "__main__":
    make_cert("/tmp/p.crt", "/tmp/p.key", "0.0.0.0")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain("/tmp/p.crt", "/tmp/p.key")
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", 8443), Proxy)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print("proxy up", file=sys.stderr, flush=True)
    srv.serve_forever()
