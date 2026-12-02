# ruff: noqa: E501
# ruff: noqa: S603, S607, S608
"""Closes C1-24-XXX's open node alarm from the web, waits for the new episode and judges it.
usage: corr_telnet_check.py <proof_dir> <base_url> <access_file> <console_container>"""

import html
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

OUT, BASE, ACCESS, SIM = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4]
USER, PASSWORD = (line.split(": ", 1)[1] for line in ACCESS.read_text().splitlines())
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


def page(alert_id: int) -> str:
    return client.get(f"/m/alerting/alert/{alert_id}").text


def words(body: str, section: str) -> str:
    found = re.search(rf'<section class="card" id="{section}".*?</section>', body, re.S)
    if not found:
        return ""
    flat = re.sub(r"\s+", " ", found[0])
    flat = re.sub(r"<(h2|h3|p|ul|ol|blockquote|table|tr)\b[^>]*>", "\n", flat)
    flat = re.sub(r"<li\b[^>]*>", "\n  - ", flat)
    flat = re.sub(r"</t[dh]>", " | ", flat)
    flat = html.unescape(re.sub(r"<[^>]+>", "", flat))
    return "\n".join(line.rstrip() for line in flat.split("\n") if line.strip())


def sql(query: str) -> str:
    return subprocess.run(
        [
            "docker",
            "exec",
            "zt-db",
            "sh",
            "-c",
            f'psql -U "$POSTGRES_USER" -d ztnms_iso_corr -qAtc "{query}"',
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


node = sql("select id from node where display_name = 'C1-24-XXX'")
old = int(
    sql(
        f"select id from alert where node_id = {node} and dedup_key like 'node:%' and state <> 'resolved'"
    )
)
before = {s: words(page(old), s) for s in ("correlacion", "diagnostico")}
(OUT / f"alarma-{old}-antes.txt").write_text(before["correlacion"] + "\n\n" + before["diagnostico"])
csrf = re.search(r'name="csrf_token" value="([^"]+)"', page(old))
assert csrf
r = client.post(f"/m/alerting/alert/{old}/resolve", data={"csrf_token": csrf[1]})
assert r.status_code == 303, r.status_code

new, payload = 0, ""
for _ in range(60):
    time.sleep(5)
    new = int(
        sql(
            f"select coalesce(max(id), 0) from alert where node_id = {node} and dedup_key like 'node:%' and id > {old}"
        )
    )
    if (
        new
        and sql(f"select count(*) from alert_event where alert_id = {new} and kind = 'correlation'")
        != "0"
    ):
        break
ok(new > old, f"a new episode opened: alarm #{new} (the previous one is #{old})")
if not new:
    sys.exit(1)
body = page(new)
diag, report = words(body, "diagnostico"), words(body, "correlacion")
(OUT / "respuesta-episodio-nuevo.txt").write_text(
    f"{BASE}/m/alerting/alert/{new}\n\n{report}\n\n{diag}\n"
)
after = {s: words(page(old), s) for s in before}
ok(
    after == before and bool(before["diagnostico"]),
    f"alarm #{old} keeps its diagnosis and report unchanged",
)

row = json.loads(sql(f"select row_to_json(d) from node_diagnosis d where alert_id = {new}"))
safe = next(a for a in row["attempts"] if a["route"] == "safe")
(OUT / "diagnostico.json").write_text(json.dumps(row, ensure_ascii=False, indent=2))
log = subprocess.run(
    ["docker", "exec", SIM, "cat", "/var/log/zt-lab-cli/console.log"],
    capture_output=True,
    text=True,
    check=True,
).stdout
(OUT / "simulador-console.log").write_text(log)
lines = log.splitlines()
kinds = [" ".join(x.split()[2:]) for x in lines]
wakes = [k for k in kinds if k.startswith("telnet wake")]
ok(
    wakes == ["telnet wake C1-24-XXX"] and all(x.startswith("2001 ") for x in lines),
    "the simulator received one Telnet session on line 2001",
)


def at(start: str) -> datetime | None:
    pairs = zip(lines, kinds, strict=True)
    return next(
        (datetime.fromisoformat(x.split()[1]) for x, k in pairs if k.startswith(start)), None
    )


login, shown, first = at("telnet login"), at("prompt-sent"), at("cmd ")
ok(
    bool(login and shown and first) and login <= shown < first,
    f"the prompt with the name left before the first command ({shown} < {first})",
)
ok(
    safe["outcome"] == "ok"
    and "identidad verificada" in safe["detail"]
    and "C1-24-XXX" in safe["detail"],
    f"identity verified: {safe['detail']}",
)
ok(
    safe["via"] == "consola SAFE «corr-consola-telnet» · línea 2001 (telnet)"
    and safe["via"] in diag
    and safe["via"] in report,
    f"the alarm shows the route: {safe['via']}",
)
ok(safe["at"][11:19] in diag, f"the alarm shows the time of the console attempt: {safe['at']}")
ssh = next(a for a in row["attempts"] if a["route"] in ("ssh", "telnet"))
ok(
    ssh["outcome"] == "not_configured",
    f"management-IP access stays apart: {ssh['route']} {ssh['outcome']}",
)
print(f"URL {BASE}/m/alerting/alert/{new}")
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
