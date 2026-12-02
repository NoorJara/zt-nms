# ruff: noqa: E501
"""Judges ``scripts/test_correlation_isolated.sh`` and saves the literal text of each alarm's report as
the web serves it. usage: corr_check.py <proof_dir> <base_url> <user> <password>"""

import html
import json
import re
import sys
from pathlib import Path

import httpx

OUT, BASE, USER, PASSWORD = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
data = json.loads((OUT / "report.json").read_text())
FAILED: list[str] = []


def ok(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAILED.append(what)


client = httpx.Client(base_url=BASE, timeout=60)
token = re.search(r'name="login_csrf" value="([^"]+)"', client.get("/login").text)
assert token
r = client.post(
    "/login", data={"username": USER, "password": PASSWORD, "login_csrf": token[1], "next": "/"}
)
assert r.status_code == 303, r.status_code


def literal(alert_id: int) -> str:
    page = client.get(f"/m/alerting/alert/{alert_id}").text
    found = re.search(r'<section class="card" id="correlacion".*?</section>', page, re.S)
    if not found:
        return ""
    body = re.sub(r"\s+", " ", found[0])
    body = re.sub(r"<(h2|h3|p|ul|ol|blockquote)\b[^>]*>", "\n", body)
    body = re.sub(r"<li\b[^>]*>", "\n  - ", body)
    body = html.unescape(re.sub(r"<[^>]+>", "", body))
    return "\n".join(line.rstrip() for line in body.split("\n") if line.strip())


texts = {}
for name, row in data.items():
    texts[name] = literal(row["alert_id"])
    (OUT / f"respuesta-{name}.txt").write_text(
        f"{BASE}/m/alerting/alert/{row['alert_id']}\n\n{texts[name]}\n"
    )
    ok(bool(texts[name]), f"{name}: the alarm page shows the report")

ok(
    set(data) == {"C1-24-XXX", "ZD-ACC3", "ZD-ACC4", "ZD-X1"},
    f"exactly the four silent nodes were diagnosed: {sorted(data)}",
)
for name in ("C1-24-XXX", "ZD-ACC3", "ZD-ACC4"):
    rep = data[name]["report"] or {}
    seg = rep.get("segment") or {}
    ok(
        rep.get("verdict") == "probable_segment"
        and (seg.get("near"), seg.get("far")) == ("zd-acc1", "C1-24-XXX"),
        f"scenario 1, {name}: probable segment zd-acc1 ↔ C1-24-XXX",
    )
    sources = {o["source"] for o in rep.get("pro", [])}
    ok(
        {"muestra de estado de interfaz", "trap linkDown"} <= sources,
        f"scenario 1, {name}: the neighbour's port down is cited from the sample and the trap",
    )
c1 = data["C1-24-XXX"]["report"] or {}
ok(
    data["C1-24-XXX"]["reached_by"] == "safe"
    and any("consola SAFE" in x["source"] for x in c1.get("readings", [])),
    "scenario 1: the console readings are kept",
)
x1 = data["ZD-X1"]["report"] or {}
ok(data["ZD-X1"]["reached_by"] is None, "scenario 2: neither management nor SAFE answered")
ok(
    x1.get("verdict") == "uncertain"
    and x1.get("segment") is None
    and "Causa no determinada" in x1.get("cause", ""),
    "scenario 2: no segment is named and the cause stays open",
)
ok(
    any("zd-y" in o["text"] for o in x1.get("con", []))
    and any("zd-z" in o["text"] for o in x1.get("con", [])),
    "scenario 2: the neighbours that still answer are evidence against",
)
for name, row in data.items():
    rep = row["report"] or {}
    observed = [
        o
        for k in ("what", "pro", "con", "readings", "audits", "dependency")
        for o in rep.get(k, [])
    ]
    ok(
        bool(observed) and all(o.get("at") and o.get("source") for o in observed),
        f"{name}: every datum shown has a time and a source ({len(observed)})",
    )
    ok(
        bool(rep.get("missing")) and bool(rep.get("checks_first")),
        f"{name}: says what to check first and what is missing",
    )
    ok(
        bool(rep.get("guide")) and rep["guide"]["quote"] in " ".join(texts[name].split()),
        f"{name}: the guide passage is quoted",
    )
for name in ("C1-24-XXX", "ZD-ACC3", "ZD-ACC4"):
    rep = data[name]["report"] or {}
    ok(
        not any("alimentación" in c for c in rep.get("checks_first", []))
        and any("respondió por consola" in o["text"] for o in rep.get("pro", [])),
        f"scenario 1, {name}: the console answer rules out C1's power as the first check",
    )
    ok(
        not any("zd-acc1 sigue respondiendo" in o["text"] for o in rep.get("con", [])),
        f"scenario 1, {name}: the answering neighbour is not counted against",
    )
ok(
    any("consulta, no un cambio" in a["proves"] for a in c1.get("audits", []))
    and any("registro de zt-nms, no en el equipo" in a["proves"] for a in c1.get("audits", [])),
    "audits: a consultation and an inventory change are told apart",
)
ok(
    "no pasa por el tramo analizado" in c1.get("safe_route", ""),
    "the SAFE server's route is known and does not cross the segment",
)
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
