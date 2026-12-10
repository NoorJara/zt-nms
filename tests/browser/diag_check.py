"""Judges the proofs of ``scripts/test_diagnosis_isolated.sh``: PASS/FAIL lines, exit 1 on a FAIL.
usage: diag_check.py <proof_dir>"""

import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
first = json.loads((OUT / "report.json").read_text())
after = json.loads((OUT / "report-after.json").read_text())
sim = (OUT / "simulador-console.log").read_text().splitlines()
forbidden = (OUT / "simulador-forbidden.log").read_text().strip()
containers = (OUT / "contenedores-del-entorno.txt").read_text().split()
FAILED: list[str] = []


def ok(cond: bool, what: str) -> None:
    print(("PASS " if cond else "FAIL ") + what, flush=True)
    if not cond:
        FAILED.append(what)


by = {d["node"]: d for d in after["diagnoses"]}
route = lambda d, r: next((a for a in d["attempts"] if a["route"] == r), None)  # noqa: E731

ok(
    containers == ["zt-test-diag-worker"],
    f"the environment has only a worker (no web, no chat): {containers}",
)
ok(
    len(after["diagnoses"]) == 4 and all(d["origin"] == "alarm" for d in after["diagnoses"]),
    "four alarms, four automatic diagnoses",
)
ok(all(a["alerts"] == 1 for a in after["alerts"]), f"one alarm episode per node: {after['alerts']}")
ok(
    len(first["diagnoses"]) == len(after["diagnoses"])
    and [d["id"] for d in first["diagnoses"]] == [d["id"] for d in after["diagnoses"]],
    "re-evaluations of the same alarms added no diagnosis",
)
ok(
    all(
        d["trigger"] == "snmp" and "SNMP" in (d["trigger_detail"] or "") for d in after["diagnoses"]
    ),
    "the origin recorded is the SNMP query that failed",
)
ok(
    all(e["n"] == 1 for e in after["timeline_events"]) and len(after["timeline_events"]) == 4,
    "each alarm has its conclusion on its timeline, once",
)

d1 = by["D1-PING-SSH"]
ok(
    route(d1, "icmp")["outcome"] == "timeout" and route(d1, "ssh")["outcome"] == "ok",
    "ping fails and SSH answers",
)
ok(
    d1["reached_by"] == "ssh" and route(d1, "safe") is None,
    "the SSH route finished it: the SAFE line was never attempted",
)
ok(not any(line.startswith("2002 ") for line in sim), "the simulator saw nothing on line 2002")

d2 = by["C1-24-XXX"]
ok(
    route(d2, "safe")["outcome"] == "ok"
    and d2["reached_by"] == "safe"
    and d2["node_state"] == "operational",
    "management down: line 2001 opened and the equipment answered",
)
cmds = [
    line.split(" cmd ")[1].split(" session=")[0]
    for line in sim
    if line.startswith("2001 ") and " cmd " in line
]
ok(
    cmds
    == [
        "'screen-length 0 temporary'",
        "'display version'",
        "'display ip interface brief'",
        "'quit'",
    ],
    f"only read-only commands reached line 2001: {cmds}",
)
ok(
    sum(1 for line in sim if line.startswith("2001 ssh wake")) == 1,
    "line 2001 was opened exactly once (no duplicated session)",
)
ok(
    "Solo se comprobó el equipo por la consola serie" in d2["conclusion"],
    "the conclusion says it was only checked by the console",
)

d3 = by["D3-OTRO-EQUIPO"]
ok(
    route(d3, "safe")["outcome"] == "identity_mismatch" and d3["node_state"] == "unknown",
    "wrong line: identity disagreement recorded, state unknown",
)
ok(
    [line for line in sim if line.startswith("2004 ssh wake")]
    and not [line for line in sim if line.startswith("2004 ") and " cmd " in line],
    "the simulator received NO command on line 2004",
)

d4 = by["D4-SIN-VIAS"]
ok(
    route(d4, "safe")["outcome"] == "no_console"
    and d4["node_state"] == "unknown"
    and "desconocido" in d4["conclusion"],
    "every route down: the attempts are listed and the state is unknown",
)
ok(forbidden == "", "the simulator refused nothing (no command outside the read list)")
print("RESULT", "FAIL" if FAILED else "PASS")
sys.exit(1 if FAILED else 0)
