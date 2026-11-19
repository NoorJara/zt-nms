#!/usr/bin/env python3
# ruff: noqa: E501
"""zt-topo-link status | down <link> | up <link> — bring a simulated link down or up. LAB ONLY.

    docker exec zt-lab-topo zt-topo-link down L2     (or: uv run python lab/scripts/lab_link.py down L2)

Both ends change: the SNMP ifOperStatus of the two ports (zt-linkstate) and the LLDP neighbour each
end shows through its CLI. Nothing else changes; zt-nms sees it at its next collection / discovery."""

import json
import sys
from pathlib import Path

STATE = Path("/state/links.json")
LINKS = [
    x["id"]
    for x in json.loads(Path("/etc/zt-lab/topo/topology.json").read_text(encoding="utf-8"))["links"]
]


def read() -> dict[str, str]:
    try:
        return dict(json.loads(STATE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def main(argv: list[str]) -> int:
    state = read()
    if argv[:1] == ["status"]:
        for link in LINKS:
            print(f"{link} {state.get(link, 'up')}")
        return 0
    if len(argv) != 2 or argv[0] not in ("down", "up") or argv[1] not in LINKS:
        print(f"usage: zt-topo-link status | down|up <{'|'.join(LINKS)}>", file=sys.stderr)
        return 2
    state[argv[1]] = argv[0]
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(STATE)  # atomic: a reader never sees half a file
    print(f"{argv[1]} {argv[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
