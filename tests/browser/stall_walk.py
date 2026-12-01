"""The demonstration of ADR-093 on the isolated copy; run it through
``scripts/test_poller_stall.sh``. From the stop to the notice nothing opens the web: the facts are
read from the database and from the ntfy receiver.

    python stall_walk.py <shots dir> <node ip> <web password>
"""

import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SHOTS, NODE_IP, PASSWORD = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
HERE = Path(__file__).resolve().parent
API, WEB, NTFY = "zt-test-stall-api", "zt-test-stall-browser", "zt-test-stall-ntfy"
POLLER = "zt-test-stall-poller"
FAILED: list[str] = []
LOG: dict[str, Any] = {"checks": [], "steps": {}}


def sh(*args: str, stdin: str | None = None) -> str:
    done = subprocess.run(args, input=stdin, capture_output=True, text=True, check=False)  # noqa: S603
    if done.returncode:
        raise RuntimeError(f"{args[:4]}: {done.stderr[-800:]}")
    return done.stdout


def env(*args: str) -> Any:
    out = sh(
        "docker", "exec", "-i", API, "python", "-", *args,
        stdin=(HERE / "stall_env.py").read_text(),
    )  # fmt: skip
    return json.loads(out.strip().splitlines()[-1])


def notices() -> list[dict[str, Any]]:
    return [json.loads(x) for x in sh("docker", "logs", NTFY).splitlines() if x.startswith("{")]


def now() -> str:
    return datetime.now(UTC).isoformat()


def ok(condition: bool, text: str) -> None:
    print(("PASS " if condition else "FAIL ") + f"{now()[11:19]} {text}", flush=True)
    LOG["checks"].append({"at": now(), "ok": bool(condition), "text": text})
    if not condition:
        FAILED.append(text)


def finish() -> None:
    LOG["notices"] = notices()
    (SHOTS / "stall.json").write_text(json.dumps(LOG, ensure_ascii=False, indent=1))
    print(f"{len(FAILED)} failed", flush=True)


def until(
    what: str, check: Callable[[dict[str, Any]], Any], seconds: int, pause: float = 5
) -> dict[str, Any]:
    end = time.time() + seconds
    while time.time() < end:
        state = env("state")
        if check(state):
            return state
        time.sleep(pause)
    ok(False, f"timeout: {what}")
    LOG["steps"][f"timeout: {what}"] = env("state")
    finish()
    raise SystemExit(1)


def shot(name: str, alert: int | None = None) -> dict[str, Any]:
    args = [f"http://{API}:8480", PASSWORD, name, *([str(alert)] if alert else [])]
    said = json.loads(
        sh("docker", "exec", WEB, "python3", "/t/stall_shot.py", *args).strip().splitlines()[-1]
    )
    for size in ("escritorio", "movil"):
        ok(said[size]["overflow"] <= 1 and not said[size]["errors"], f"{name} {size}: page fits")
    return said


def step(name: str, state: dict[str, Any], web: dict[str, Any] | None = None) -> None:
    LOG["steps"][name] = {"state": state, "web": web, "notices": notices()}
    lanes = ", ".join(f"{x['label']} {x['state']}" for x in state["collection"]["lanes"])
    print(f"=== {name}: {state['overall']} · {lanes} · muestras {len(state['samples'])}")


def lane(state: dict[str, Any], kind: str = "snmp") -> dict[str, Any]:
    return next(x for x in state["collection"]["lanes"] if x["lane"] == kind)


env("seed", NODE_IP, PASSWORD)
end = time.time() + 300
while env("item")["item"] is None:
    if time.time() > end:
        raise SystemExit("the node was not discovered")
    time.sleep(5)
time.sleep(5)
env("item")  # again: discovery may have activated more after the first answer

first = until("first sample", lambda s: len(s["samples"]) >= 1, 700)
step("primera muestra", first)
second_expected = lane(first)["next_due"]
LOG["second_expected"] = second_expected
# between the two reads: watched every 30 s
seen: list[tuple[str, str, str, int]] = []
shot_done = False
started = time.time()
while True:
    state = env("state")
    if len(state["samples"]) >= 2:
        break
    seen.append((state["now"], state["collection"]["status"], lane(state)["state"],
                 len(notices())))  # fmt: skip
    if not shot_done and time.time() - started > 200:
        step("entre sondeos", state, shot("entre-sondeos"))
        shot_done = True
    if time.time() - started > 700:
        ok(False, "no second sample")
        break
    time.sleep(30)
LOG["between"] = seen
ok(bool(seen) and all(x[1] == "ok" for x in seen), f"between the reads: ok in {len(seen)} looks")
ok(all(x[2] == "waiting" for x in seen), "between the reads: «esperando el próximo sondeo»")
second = env("state")
ok(len(second["samples"]) >= 2, f"two normal reads: {second['samples'][:2]}")
ok(not second["alerts"] and not notices(), "no alert and no notice while normal")
step("segunda muestra", second)

time.sleep(40)
state = env("state")
LOG["next_expected_at_stop"] = lane(state)["next_due"]
sh("docker", "stop", POLLER)
LOG["stopped_at"] = now()
ok(True, f"poller stopped; next read was expected {lane(state)['next_due']}")
degraded = until("one notice", lambda s: notices(), 900)
LOG["noticed_at"] = notices()[0]["at"]
ok(len(notices()) == 1, f"notice: {notices()[0]['body']}")
alert = degraded["alerts"][-1]
ok(len(degraded["alerts"]) == 1 and alert["state"] == "active", f"one alert #{alert['id']}")
step("detección", degraded)
web = shot("detenido", alert["id"])
ok(web["escritorio"]["api"] == 503 and web["escritorio"]["api_collection"] == "degraded",
   "the web is available; the API answers 503 with the same decision")  # fmt: skip
# the failure persists: past the expected read and well beyond: still one of each
until("overdue work listed", lambda s: lane(s)["state"] == "overdue", 900, 10)
time.sleep(420)
persisting = env("state")
ok(len(persisting["alerts"]) == 1, "still one alert while it persists")
ok(len(notices()) == 1, f"still one notice ({len(notices())})")
step("persiste", persisting, shot("persiste", alert["id"]))

sh("docker", "start", POLLER)
LOG["restored_at"] = now()
ok(True, "poller started again")
recovered = until(
    "recovery", lambda s: s["alerts"][-1]["state"] == "resolved", 900
)  # fmt: skip
incident = recovered["collection"]["incident"]
ok(incident["status"] == "recovered" and bool(incident["evidence"]), str(incident["evidence"]))
ok(recovered["overall"] != "degraded" or recovered["poller"]["status"] != "degraded",
   "the poller is no longer degraded")  # fmt: skip
ok(len(recovered["alerts"]) == 1, "the same alert, closed")
step("recuperado", recovered, shot("recuperado", alert["id"]))
time.sleep(330)  # ntfy waits its minimum interval before saying the all clear
final = env("state")
said = [n["body"] for n in notices()]
ok(len(final["alerts"]) == 1 and sum("críticas" in b for b in said) == 1,
   f"one failure notice in the whole run: {said}")  # fmt: skip
step("final", final)
finish()
sys.exit(1 if FAILED else 0)
