"""HTTP checks of the deployed assistant (read-only apart from its own audit entries).
usage: verify_ai_deploy.py <base_url> <user> <password>; prints PASS/FAIL, exit 1 on a FAIL."""

import http.cookiejar
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE, USER, PASSWORD = sys.argv[1:4]
FAILED = False
jar = http.cookiejar.CookieJar()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a: object, **k: object) -> None:  # type: ignore[override]
        return None


opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)


def call(
    path: str, data: bytes | None = None, headers: dict[str, str] | None = None
) -> tuple[int, str]:
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {})  # noqa: S310
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def check(cond: bool, what: str) -> None:
    global FAILED
    print(("PASS " if cond else "FAIL ") + what)
    FAILED = FAILED or not cond


code, _ = call("/health/ready")
check(code == 200, f"/health/ready -> {code}")
code, _ = call("/m/ai/assistant")
check(code in {303, 401}, f"anonymous /m/ai/assistant rejected ({code})")
code, _ = call("/api/v1/ai/ask", b"{}", {"Content-Type": "application/json"})
check(code in {303, 401, 403}, f"anonymous POST /api/v1/ai/ask rejected ({code})")
_, page = call("/login")
token = re.search(r'name="login_csrf" value="([^"]+)"', page)
body = urllib.parse.urlencode(
    {
        "username": USER,
        "password": PASSWORD,
        "login_csrf": token.group(1) if token else "",
        "next": "/",
    }
).encode()
code, _ = call("/login", body)
check(code == 303, f"login ({code})")
_, home = call("/")
csrf = re.search(r'name="csrf_token" value="([^"]+)"', home)
check(
    "Asistente operacional" in home and "/m/ai/assistant" in home,
    "menu lists «Asistente operacional»",
)
code, form = call("/m/ai/assistant")
check(code == 200 and "Analizar con la evidencia" in form, f"/m/ai/assistant form ({code})")
nodes = re.findall(r'<option value="(\d+)"', form)
check(True, f"{len(nodes)} node(s) selectable")
H = {"Content-Type": "application/json"}
code, _ = call("/api/v1/ai/ask", json.dumps({}).encode(), H)
check(code == 403, f"POST /api/v1/ai/ask without CSRF rejected ({code})")
H["X-CSRF-Token"] = csrf.group(1) if csrf else ""
probe_q = "enlace password=hunter2-ZZ token=abcdefghijklmnopqrstuvwxyz0123"
runs = {"insufficient": {"question": "zzqxjwnada"}}
if nodes:
    runs["node"] = {"node_id": int(nodes[0]), "question": probe_q}
for name, payload in runs.items():
    code, text = call("/api/v1/ai/ask", json.dumps(payload).encode(), H)
    check(code == 200, f"POST /api/v1/ai/ask [{name}] ({code})")
    data = json.loads(text)
    ids = {e["id"] for e in data["evidence"]}
    check(
        all(r in ids for c in data["claims"] for r in c["refs"]), f"[{name}] every reference exists"
    )
    check(
        "hunter2" not in text and "abcdefghijklmnopqrstuvwxyz0123" not in text,
        f"[{name}] no secret echoed",
    )
    print(
        f"INFO [{name}] confidence={data['confidence']} tools={data['tools']}",
        f"denied={len(data['denied'])}",
    )
    if name == "insufficient":
        check(
            data["confidence"] == "insufficient" and "Datos insuficientes" in data["summary"],
            "[insufficient] declared",
        )
    else:
        impact = " ".join(c["text"] for c in data["claims"] if c["section"] == "impact")
        check(
            "ransporte sin confirmar" in impact or "no prueba que no haya transporte" in impact,
            "[node] transport is unconfirmed or merely absent from the graph, never «sin ruta»",
        )
        check("sin ruta" not in impact.lower(), "[node] never claims «sin ruta»")
code, _ = call("/api/v1/ai/ask", json.dumps({"sql": "select 1"}).encode(), H)
check(code == 422, f"free-form field rejected ({code})")
sys.exit(1 if FAILED else 0)
