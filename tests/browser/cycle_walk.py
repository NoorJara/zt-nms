"""The life of an alarm by the normal route: a simulated SNMP agent whose values change, the real
discovery, poller, evaluator, trap receiver and web, on an isolated database. Run it through
``scripts/test_alarm_cycle.sh``, which creates and removes the containers. SYNTHETIC lab data.

    python cycle_walk.py <shots dir> <node ip> <web password>
"""

import json
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

SHOTS, NODE_IP, PASSWORD = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
HERE = Path(__file__).resolve().parent
API, SNMP, WEB = "zt-test-cycle-api", "zt-test-cycle-snmp", "zt-test-cycle-browser"
DATA = "/run/zt-data/node0/zt-huawei.snmprec"
FAILED: list[str] = []
LOG: list[dict[str, Any]] = []


def sh(*args: str, stdin: str | None = None) -> str:
    done = subprocess.run(args, input=stdin, capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode:
        raise RuntimeError(f"{args[:4]}: {done.stderr[-800:]}")
    return done.stdout


def env(*args: str) -> Any:
    out = sh(
        "docker", "exec", "-i", API, "python", "-", *args,
        stdin=(HERE / "cycle_env.py").read_text(),
    )  # fmt: skip
    return json.loads(out.strip().splitlines()[-1])


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + text, flush=True)
    if not condition:
        FAILED.append(text)


def until(
    what: str, check: Callable[[dict[str, Any]], Any], seconds: int = 600, pause: float = 8
) -> dict[str, Any]:
    end = time.time() + seconds
    while time.time() < end:
        state = env("state")
        if check(state):
            return state
        time.sleep(pause)
    ok(False, f"timed out waiting for {what}")
    LOG.append({"step": f"timeout: {what}", "state": env("state")})
    finish()
    raise SystemExit(1)


def set_value(oid: str, value: int) -> None:
    key = oid.replace(".", r"\.")
    sh("docker", "exec", "-u", "0", SNMP, "sed", "-i",
       rf"s/^{key}|\([0-9]*\)|.*/{oid}|\1|{value}/", DATA)  # fmt: skip
    ok(f"{oid}|" in sh("docker", "exec", SNMP, "grep", "-m1", f"^{oid}|", DATA), f"agent: {oid}")


def reading(state: dict[str, Any], item: int) -> dict[str, Any]:
    return next((r for r in state["readings"] if r["id"] == item), {})


def alarm(state: dict[str, Any], key: str) -> dict[str, Any] | None:
    found = [a for a in state["alerts"] if a["key"] == key]
    return found[-1] if found else None


def record(step: str, state: dict[str, Any], one: dict[str, Any], shot: str) -> dict[str, str]:
    said = json.loads(
        sh(
            "docker", "exec", WEB, "python3", "/t/cycle_shot.py", f"http://{API}:8480", "ciclo",
            PASSWORD, str(one["id"]), f"/shots/{shot}",
        ).strip().splitlines()[-1]
    )  # fmt: skip
    LOG.append({"step": step, "at": state["now"], "alarm": one, "node": state["node"], "web": said})
    print(f"\n=== {step} · alarma #{one['id']} {one['state']} ({one['condition']})")
    for label, text in one["brief"].items():
        print(f"    {label}: {text}")
    print("    historial: " + ", ".join(f"{h['kind']} {h['time'][11:19]}" for h in one["history"]))
    return said


def link_down(ifindex: str) -> None:
    sh("docker", "exec", SNMP, "python", "/lab/trapgen.py", "--target",
       "zt-test-cycle-trapd:1162", "--community", "zt-huawei", "linkDown", "--ifindex",
       str(ifindex))  # fmt: skip


def reason(one: dict[str, Any]) -> str:
    return next((h["message"] for h in reversed(one["history"]) if h["kind"] == "resolved"), "")


def finish() -> None:
    (SHOTS / "recorrido.json").write_text(json.dumps(LOG, indent=1, ensure_ascii=False))


def main() -> None:
    env("seed", NODE_IP, PASSWORD)
    found: list[dict[str, Any]] = []
    end = time.time() + 420
    while time.time() < end:
        found = env("items")["items"]
        if {i["metric"] for i in found} == {"optic.rx_power", "if.oper_status"}:
            break
        time.sleep(8)
    optic = next(i for i in found if i["metric"] == "optic.rx_power")
    ports = [i for i in found if i["metric"] == "if.oper_status"]
    scale = float(optic["attrs"].get("scale", 1))
    limits = optic["attrs"].get("thresholds") or {}
    low = float(limits.get("warn_low", -20.0))
    band = 1.0  # dB between the opening and the recovery limit (default and transceiver rules)
    values = {
        "abre": low - 4.3, "empeora": low - 5.5, "mejora": low - 2.0,
        "banda": low + band / 2, "recupera": low + band + 1.0,
    }  # fmt: skip
    print(f"óptica {optic['instance']}: límite bajo {low} dBm; límites del equipo: {limits}")

    def put(dbm: float) -> None:
        set_value(optic["oid"], round(dbm / scale))

    def read_as(dbm: float) -> Callable[[dict[str, Any]], bool]:
        return lambda s: (
            abs((reading(s, optic["id"]).get("last_value") or 0) - dbm) < 0.05
            and not reading(s, optic["id"]).get("last_error")
        )

    key = f"item:{optic['id']}:optic.rx_power"
    put(values["abre"])
    env("monitor", str(optic["id"]), "on")
    first = until("first reading", read_as(values["abre"]), 240)
    ok(alarm(first, key) is None, "one reading below the limit does not open (5 min rule)")
    state = until("the alarm", lambda s: alarm(s, key), 720)
    one = alarm(state, key)
    assert one is not None
    number = one["id"]
    ok(one["brief"]["Condición técnica"].startswith("RX sigue en"), "opened: «RX sigue en»")
    record("1 abre", state, one, "1-abre")

    def step(name: str, shot: str, dbm: float, head: str) -> None:
        put(dbm)
        s = until(
            name,
            lambda s: (
                read_as(dbm)(s)
                and (alarm(s, key) or {})
                .get("brief", {})
                .get("Condición técnica", "")
                .startswith(head)
            ),
            240,
        )
        a = alarm(s, key)
        assert a is not None
        ok(a["id"] == number, f"{name}: the same alarm #{number}")
        record(name, s, a, shot)

    limit = f"{low + band:g}".replace("-", "\N{MINUS SIGN}")
    closes = f"para alcanzar el cierre en {limit} dBm"  # the warning rule holds it until here
    ok(closes in one["brief"]["Condición técnica"], f"opened: {closes}")
    step("2 empeora", "2-empeora", values["empeora"], "RX empeoró")
    step("3 mejora sin recuperarse", "3-mejora", values["mejora"], "RX mejoró")
    step("4 sobre el límite, sin cumplir la recuperación", "4-banda", values["banda"], "RX mejoró")
    last = alarm(env("state"), key)
    assert last is not None
    half = "Alarma en aviso. Faltan 0,5 dB"
    ok(half in last["brief"]["Condición técnica"], f"4: «{half}»")

    # --- no samples: the agent stops answering ---------------------------------------------
    sh("docker", "pause", SNMP)
    s = until(
        "node without answer",
        lambda s: any(a["key"].startswith("node:") and a["state"] != "resolved"
                      for a in s["alerts"])
        and (alarm(s, key) or {}).get("condition") == "unknown",
        600,
    )  # fmt: skip
    a = alarm(s, key)
    assert a is not None
    ok(a["state"] == "active", "silence did not close the optic alarm")
    record("5 sin muestras: óptica", s, a, "5-sin-muestras")
    node = next(x for x in s["alerts"] if x["key"].startswith("node:"))
    record("5 sin muestras: nodo", s, node, "5-nodo-sin-respuesta")
    sh("docker", "unpause", SNMP)
    put(values["banda"])
    s = until(
        "node answers",
        lambda s: (alarm(s, node["key"]) or {}).get("state") == "resolved"
        and read_as(values["banda"])(s),
        600,
    )  # fmt: skip
    closed = alarm(s, node["key"])
    assert closed is not None
    ok(closed["by"] == "auto", "the node alarm closed by itself when it answered")
    record("6 el nodo vuelve a responder", s, closed, "6-nodo-recuperado")

    # --- recovery ---------------------------------------------------------------------------
    put(values["recupera"])
    s = until("recovery", lambda s: (alarm(s, key) or {}).get("state") == "resolved", 300)
    a = alarm(s, key)
    assert a is not None
    ok(a["id"] == number and a["by"] == "auto", f"#{number} resolved by itself")
    ok(a["brief"]["Condición técnica"].startswith("Recuperación confirmada por sondeo"),
       "«recuperación confirmada por sondeo»")  # fmt: skip
    kinds = [h["kind"] for h in a["history"]]
    ok(kinds[0] == "opened" and kinds[-1] == "resolved" and kinds.count("resolved") == 1,
       "history: opened first, resolved once")  # fmt: skip
    ok("Faltan" not in a["brief"]["Condición técnica"], "closed: nothing pending")
    said = record("7 recuperación confirmada", s, a, "7-se-recupera")
    ok("Recuperación confirmada" in said["activity"], "activity: «Recuperación confirmada»")

    # --- a fall, a confirmed recovery and a second fall inside the de-dup window ------------
    port, other = ports[0], ports[1]
    oper = f"1.3.6.1.2.1.2.2.1.8.{port['ifindex']}"
    env("monitor", str(port["id"]), "on", "10")
    before = until("port read", lambda s: reading(s, port["id"]).get("last_text") == "up", 240, 1)
    seen_at = reading(before, port["id"])["last_at"]
    until("a fresh read", lambda s: reading(s, port["id"]).get("last_at") != seen_at, 60, 0.5)
    started = time.monotonic()
    link_down(port["ifindex"])
    s = until(
        "first fall closed by a later reading",
        lambda s: any(a["source"] == "trap" and a["state"] == "resolved" for a in s["alerts"]),
        60,
        0.5,
    )
    set_value(oper, 2)
    link_down(port["ifindex"])
    elapsed = time.monotonic() - started
    ok(elapsed < 30, f"second linkDown {elapsed:.1f} s after the first (window: 30 s)")
    s = until(
        "second fall",
        lambda s: (
            sum(a["source"] == "trap" for a in s["alerts"]) == 2
            and reading(s, port["id"]).get("last_text") == "down"
        ),
        90,
        1,
    )
    first, second = [a for a in s["alerts"] if a["source"] == "trap"]
    ok(first["state"] == "resolved" and "confirmada por sondeo" in reason(first),
       "first fall: recovery confirmed by a reading")  # fmt: skip
    ok(second["state"] == "active" and second["id"] != first["id"], "second fall: a new alarm")
    link_down(port["ifindex"])
    time.sleep(5)
    s = env("state")
    ok(sum(a["source"] == "trap" for a in s["alerts"]) == 2, "repeated while open: grouped")
    first, second = [a for a in s["alerts"] if a["source"] == "trap"]
    record("8 primera caída recuperada", s, first, "8-primera-caida")
    ok("posterior al linkDown" in first["brief"]["Condición técnica"],
       "first fall: says which reading confirmed it")  # fmt: skip
    said = record("9 segunda caída", s, second, "9-segunda-caida")
    ok("Falla abierta" in said["activity"], "activity: the second fall is open")
    set_value(oper, 1)
    s = until(
        "second fall recovered",
        lambda s: (alarm(s, second["key"]) or {}).get("state") == "resolved",
        90,
        1,
    )

    # --- a change of configuration while the RX stays low -----------------------------------
    put(values["abre"])
    s = until(
        "the second optic alarm",
        lambda s: (
            (alarm(s, key) or {}).get("id") != number
            and (alarm(s, key) or {}).get("state") == "active"
        ),
        720,
    )
    again = alarm(s, key)
    assert again is not None
    record("12 la RX vuelve a caer", s, again, "12-rx-baja")
    env("relax", str(optic["id"]))
    s = until("closed by configuration", lambda s: (alarm(s, key) or {}).get("state") == "resolved")
    again = alarm(s, key)
    assert again is not None
    ok("cambio de configuración" in reason(again), "reason: change of configuration")
    ok("RX relajada (warning)" in again["brief"]["Condición técnica"], "the reason is whole")
    ok(read_as(values["abre"])(s), "the RX is still low")
    said = record("13 cierre por cambio de configuración", s, again, "13-cierre-configuracion")
    ok("Cierre por configuración" in said["activity"], "activity: «Cierre por configuración»")
    ok("Recuperación confirmada" not in again["brief"]["Condición técnica"], "not a recovery")

    # --- a deactivated item ------------------------------------------------------------------
    oper = f"1.3.6.1.2.1.2.2.1.8.{other['ifindex']}"
    set_value(oper, 2)
    env("monitor", str(other["id"]), "on")
    down = f"item:{other['id']}:if.oper_status"
    s = until("interface down", lambda s: alarm(s, down), 300)
    d = alarm(s, down)
    assert d is not None
    record("10 interfaz caída", s, d, "10-puerto-caido")
    env("monitor", str(other["id"]), "off")
    s = until("deactivated", lambda s: (alarm(s, down) or {}).get("state") == "resolved", 180)
    d = alarm(s, down)
    assert d is not None
    ok(d["brief"]["Condición técnica"].startswith("Cerrada sin recuperación confirmada")
       and "se desactivó el ítem" in d["brief"]["Condición técnica"],
       "deactivation is told as that action")  # fmt: skip
    record("11 ítem desactivado", s, d, "11-desactivado")
    finish()
    print(f"\n{len(FAILED)} fallos")
    raise SystemExit(1 if FAILED else 0)


main()
