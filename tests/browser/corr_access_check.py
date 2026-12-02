# ruff: noqa: E501, S602, S603, S607, S608
"""The four SAFE access cases of ``scripts/test_console_access_demo.sh``, driven as an operator
does (web form for the line, chat for «diagnose now», the alarm for the automatic one) and counted
on the simulator's own log. usage: <proof_dir> <base_url> <access_file> <console> <observe_cmd>"""

import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import httpx

OUT, BASE, ACCESS, SIM, OBSERVE = (
    Path(sys.argv[1]),
    sys.argv[2],
    Path(sys.argv[3]),
    sys.argv[4],
    sys.argv[5],
)
USER, PASSWORD = (line.split(": ", 1)[1] for line in ACCESS.read_text().splitlines())
PREP = json.loads((OUT / "preparacion.json").read_text())
FAILED: list[str] = []
CASES: dict[str, object] = {}


def ok(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAILED.append(what)


client = httpx.Client(base_url=BASE, timeout=180)
token = re.search(r'name="login_csrf" value="([^"]+)"', client.get("/login").text)
assert token
assert (
    client.post(
        "/login", data={"username": USER, "password": PASSWORD, "login_csrf": token[1], "next": "/"}
    ).status_code
    == 303
)
NODE = PREP["node"]
CSRF = re.search(r'name="csrf_token" value="([^"]+)"', client.get(f"/inventory/nodes/{NODE}").text)
assert CSRF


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


def log() -> list[str]:
    return subprocess.run(
        ["docker", "exec", SIM, "cat", "/var/log/zt-lab-cli/console.log"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()


def line(port: int, credential: int) -> None:
    r = client.post(
        f"/m/cli/nodes/{NODE}/console",
        data={
            "csrf_token": CSRF[1],
            "next": "inventory",
            "console_server_id": PREP["server"],
            "console_port": port,
            "console_credential_id": credential,
        },
    )
    assert r.status_code == 303, r.text[:300]


def ask() -> None:
    r = client.post(
        "/api/v1/ai/chat",
        json={"question": "Diagnostica C1-24-XXX ahora"},
        headers={"X-CSRF-Token": CSRF[1]},
    )
    assert r.status_code == 200, r.text[:300]


def last_diagnosis() -> dict:
    return json.loads(
        sql(
            f"select row_to_json(d) from node_diagnosis d where node_id = {NODE} order by id desc limit 1"
        )
    )


def count(name: str, lines: list[str], attempts: list[dict]) -> dict[str, object]:
    said = [x.split() for x in lines]
    out: dict[str, object] = {
        "sesiones": sum(1 for s in said if s[3] == "wake"),
        "intentos_de_autenticacion": sum(1 for s in said if s[3] == "auth"),
        "autenticaciones_aceptadas": sum(1 for s in said if s[3:5] == ["auth", "ok"]),
        "comandos": sum(1 for s in said if s[2] == "cmd"),
        "resultado_safe": [a["outcome"] for a in attempts],
        "detalle": [a["detail"] for a in attempts],
    }
    CASES[name] = out
    (OUT / f"simulador-{name}.log").write_text("\n".join(lines) + "\n")
    print(
        f"CASE {name}: {json.dumps({k: v for k, v in out.items() if k != 'detalle'}, ensure_ascii=False)}"
    )
    return out


def safe_of(row: dict) -> dict:
    return next(a for a in row["attempts"] if a["route"] == "safe")


def by_chat(name: str) -> dict[str, object]:
    time.sleep(2)
    before = len(log())
    ask()
    time.sleep(1)
    return count(name, log()[before:], [safe_of(last_diagnosis())])


def open_alarm() -> int:
    return int(
        sql(
            f"select coalesce(max(id), 0) from alert where node_id = {NODE} and dedup_key like 'node:%' and state <> 'resolved'"
        )
    )


def new_episode() -> int:
    old = open_alarm()
    if old:
        csrf = re.search(
            r'name="csrf_token" value="([^"]+)"', client.get(f"/m/alerting/alert/{old}").text
        )
        assert csrf
        assert (
            client.post(
                f"/m/alerting/alert/{old}/resolve", data={"csrf_token": csrf[1]}
            ).status_code
            == 303
        )
    for _ in range(60):
        time.sleep(1)
        new = open_alarm()
        if new and new != old:
            return new
    raise SystemExit("no new episode")


def finished(alert: int) -> dict:
    for _ in range(90):
        got = sql(
            f"select row_to_json(d) from node_diagnosis d where alert_id = {alert} and status = 'done'"
        )
        if got:
            return json.loads(got)
        time.sleep(2)
    raise SystemExit("the alarm's diagnosis did not finish")


def node_page() -> str:
    return client.get(f"/inventory/nodes/{NODE}").text


def env(command: str) -> dict:
    got = subprocess.run(
        OBSERVE.replace("__CMD__", command), shell=True, check=False, capture_output=True, text=True
    )
    if got.returncode:
        raise SystemExit(f"env {command} failed: {got.stdout[-1500:]} {got.stderr[-3000:]}")
    return json.loads(got.stdout.strip().splitlines()[-1])


sql("delete from console_line")
# 0a. no expected identity: neither the sysName nor a configured one
line(2001, PREP["good"])
name = sql(f"select sys_name from node where id = {NODE}")
sql(f"update node set sys_name = null, console_expected_name = null where id = {NODE}")
c = by_chat("sin-identidad-esperada")
ok(
    c["resultado_safe"] == ["not_configured"]
    and c["sesiones"] == 0
    and c["intentos_de_autenticacion"] == 0
    and c["comandos"] == 0,
    "no expected identity: zero connections, zero credentials, zero commands",
)
sql(f"update node set sys_name = '{name}' where id = {NODE}")
# 0b. no SAFE credential
line(2001, "")
c = by_chat("sin-credencial-safe")
ok(
    c["resultado_safe"] == ["not_configured"]
    and c["sesiones"] == 0
    and "Falta asignar credencial SAFE" in c["detalle"][0]
    and "Falta asignar credencial SAFE" in node_page(),
    "no SAFE credential: said on the node page and in the diagnosis, nothing opened",
)
# 1. a line wired to another device
line(2002, PREP["good"])
c = by_chat("linea-a-otro-equipo")
ok(
    c["resultado_safe"] == ["identity_mismatch"] and c["comandos"] == 0,
    "wrong line: identity mismatch and not one command",
)
ok(
    c["sesiones"] == 1 and c["intentos_de_autenticacion"] == 1,
    "wrong line: one session, one authentication attempt",
)
c = by_chat("linea-reservada-tras-otro-equipo")
ok(
    c["resultado_safe"] == ["busy"] and c["sesiones"] == 0,
    "the line of the unconfirmed session stays reserved: nothing opened",
)
# 2. a rejected credential
line(2001, PREP["wrong"])
c = by_chat("credencial-rechazada")
ok(
    c["resultado_safe"] == ["auth_rejected"] and c["comandos"] == 0,
    "rejected credential: the attempt ends there",
)
ok(
    c["sesiones"] == 1 and c["intentos_de_autenticacion"] == 1,
    "rejected credential: one session, one attempt, no other set tried",
)
# 3. the alarm and the chat at the same time
line(2001, PREP["good"])
before = len(log())
alert = new_episode()
for _ in range(60):
    if any(" wake " in x for x in log()[before:]):
        break
    time.sleep(0.5)
asked = threading.Thread(target=ask)
asked.start()
auto = finished(alert)
asked.join()
time.sleep(2)
chat_row = json.loads(
    sql(
        f"select row_to_json(d) from node_diagnosis d where node_id = {NODE} and origin = 'chat' order by id desc limit 1"
    )
)
lines = log()[before:]
c = count("dos-a-la-vez", lines, [safe_of(auto), safe_of(chat_row)])
order = [s.split()[3] for s in lines if s.split()[3] in ("wake", "logout")]
ok(
    chat_row["created_at"] < auto["finished_at"],
    "the chat asked while the alarm's diagnosis was running",
)
ok(order == ["wake", "logout", "wake", "logout"], f"never two sessions on the line: {order}")
ok(
    c["resultado_safe"] == ["ok", "ok"]
    and c["sesiones"] == 2
    and c["intentos_de_autenticacion"] == 2
    and c["comandos"] == 8,
    "both were served, one after the other",
)
# 4. cancellations with a far end that delays the closing (the simulator takes 3 s per line)
for name, settle in (
    ("cancelacion-cierre-confirmado", 10),
    ("cancelacion-cierre-sin-confirmar", 1),
):
    time.sleep(3)
    before = len(log())
    got = env(f"cancel {settle}")
    time.sleep(4)
    lines = log()[before:]
    c = count(name, lines, [{"outcome": got["second"]["safe"], "detail": got["second"]["detail"]}])
    c["cancelacion"] = got
    order = [s.split()[3] for s in lines if s.split()[3] in ("wake", "logout")]
    common = (
        got["cancelled"]
        and got["first"]["status"] == "failed"
        and got["line_while_closing"] == ["active"]
    )
    if settle > 3:
        ok(
            bool(common)
            and got["line_after_first"] in ([], ["active"])
            and got["second"]["safe"] == "ok"
            and order == ["wake", "logout", "wake", "logout"],
            f"cancelled, closing confirmed: the second request waited its turn ({order})",
        )
    else:
        ok(
            bool(common)
            and got["line_after_first"] == ["unconfirmed"]
            and got["second"]["safe"] == "busy"
            and c["sesiones"] == 1,
            f"cancelled, closing not confirmed in time: reserved, the second one opens nothing ({order})",
        )
# 5. the valid case, a new episode, after an earlier fall of the same port that had recovered
env("history")
env("observe")
time.sleep(35)  # the synthetic port sample opens its interface alarm
before = len(log())
alert = new_episode()
env("observe")
auto = finished(alert)
time.sleep(40)  # one more correlation refresh
lines = log()[before:]
c = count("caso-valido", lines, [safe_of(auto)])
safe = safe_of(auto)
ok(
    c["resultado_safe"] == ["ok"]
    and c["sesiones"] == 1
    and c["intentos_de_autenticacion"] == 1
    and c["comandos"] == 4,
    "valid case: one session, one attempt, four commands (paging, two reads, quit)",
)
ok(
    all(x.startswith("2001 ") for x in lines)
    and safe["via"] == "consola SAFE «corr-consola-telnet» · línea 2001 (telnet)",
    f"Telnet line 2001: {safe['via']}",
)
stamp = [
    datetime.fromisoformat(x.split()[1])
    for x in lines
    if " prompt-sent " in f" {x} " or x.split()[2] == "cmd"
]
shown = next(datetime.fromisoformat(x.split()[1]) for x in lines if "prompt-sent" in x)
ok(
    shown < next(datetime.fromisoformat(x.split()[1]) for x in lines if x.split()[2] == "cmd")
    and bool(stamp),
    "the prompt with the name left before the first command",
)
report = json.loads(
    sql(
        f"select payload from alert_event where alert_id = {alert} and kind = 'correlation' order by time desc, id desc limit 1"
    )
)
(OUT / "informe.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
ok(
    report["verdict"] == "probable_segment" and len(report["basis"]) == 4,
    f"the positive case holds: {report['headline']}",
)
sources = sorted(x["source"].split(" #")[0] for x in report["pro"] if x.get("incident"))
ok(
    {"muestra de estado de interfaz", "trap linkDown"} <= set(sources),
    f"records of one incident are tied together: {sources}",
)
labels = {x["incident"] for x in report["pro"] if x.get("incident")}
older = {x["incident"] for x in report["earlier"] if x.get("incident")}
ok(
    len(labels) == 1 and bool(older - labels) and not labels & older,
    f"two falls of one port are two episodes: now {sorted(labels)}, before {sorted(older)}",
)
(OUT / "casos.json").write_text(json.dumps(CASES, ensure_ascii=False, indent=2))
print(f"ALERT {alert}")
print(f"URL {BASE}/m/alerting/alert/{alert}")
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
