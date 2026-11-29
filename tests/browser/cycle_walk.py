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


def until(what: str, check: Callable[[dict[str, Any]], Any], seconds: int = 600) -> dict[str, Any]:
    end = time.time() + seconds
    while time.time() < end:
        state = env("state")
        if check(state):
            return state
        time.sleep(8)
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


def record(step: str, state: dict[str, Any], one: dict[str, Any], shot: str) -> None:
    said = sh(
        "docker", "exec", WEB, "python3", "/t/cycle_shot.py", f"http://{API}:8480", "ciclo",
        PASSWORD, str(one["id"]), f"/shots/{shot}.png",
    )  # fmt: skip
    LOG.append({"step": step, "at": state["now"], "alarm": one, "node": state["node"], "web": said})
    print(f"\n=== {step} · alarma #{one['id']} {one['state']} ({one['condition']})")
    for label, text in one["brief"].items():
        print(f"    {label}: {text}")
    print("    historial: " + ", ".join(f"{h['kind']} {h['time'][11:19]}" for h in one["history"]))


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

    closes = f"cierra con {low + band:g} dBm o más"  # the warning rule holds it until here
    ok(closes in one["brief"]["Condición técnica"], f"opened: {closes}")
    step("2 empeora", "2-empeora", values["empeora"], "Empeoró")
    step("3 mejora sin recuperarse", "3-mejora", values["mejora"], "Mejoró, pero sigue baja")
    step("4 sobre el límite, sin cumplir la recuperación", "4-banda", values["banda"], "Mejoró")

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
    ok(a["brief"]["Condición técnica"].startswith("Se recuperó"), "«se recuperó»")
    kinds = [h["kind"] for h in a["history"]]
    ok(kinds[0] == "opened" and kinds[-1] == "resolved" and kinds.count("resolved") == 1,
       "history: opened first, resolved once")  # fmt: skip
    ok("cierra con" not in a["brief"]["Condición técnica"], "closed: no pending criterion")
    record("7 se recupera sola", s, a, "7-se-recupera")

    # --- a linkDown trap whose linkUp never comes -------------------------------------------
    port, other = ports[0], ports[1]
    sh("docker", "exec", SNMP, "python", "/lab/trapgen.py", "--target",
       "zt-test-cycle-trapd:1162", "--community", "zt-huawei", "linkDown", "--ifindex",
       str(port["ifindex"]))  # fmt: skip
    s = until(
        "trap alarm",
        lambda s: any(a["source"] == "trap" for a in s["alerts"]),
        120,
    )
    t = next(a for a in s["alerts"] if a["source"] == "trap")
    ok(t["key"].endswith(f":link:{port['ifindex']}"), "linkDown opened its alarm")
    record("8 trap linkDown sin lectura del puerto", s, t, "8-trap-abre")
    env("monitor", str(port["id"]), "on")
    s = until(
        "trap alarm closed by a reading",
        lambda s: (alarm(s, t["key"]) or {}).get("state") == "resolved",
        300,
    )
    t = alarm(s, t["key"])
    assert t is not None
    ok(reading(s, port["id"]).get("last_text") == "up", "the port was read up")
    record("9 la lectura del puerto cierra la alarma del trap", s, t, "9-trap-cerrada")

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
    ok(d["brief"]["Condición técnica"].startswith("No consta que se recuperara"),
       "deactivation is not told as a recovery")  # fmt: skip
    record("11 ítem desactivado", s, d, "11-desactivado")
    finish()
    print(f"\n{len(FAILED)} fallos")
    raise SystemExit(1 if FAILED else 0)


main()
