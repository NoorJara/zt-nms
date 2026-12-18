#!/usr/bin/env bash
# Sends ONE linkDown trap (v2c) to the lab trap receiver, with the source address of a lab node.
# LAB ONLY: it runs inside the lab container that owns that address and refuses anything else.
#
#   lab/scripts/send_test_trap.sh [source_ip] [community] [ifindex] [container] [target_container]
#   defaults: 172.31.10.22  zt-huawei  2  zt-lab-snmpsim  zt-trapd
set -euo pipefail
SRC="${1:-172.31.10.22}"; COMMUNITY="${2:-zt-huawei}"; IFINDEX="${3:-2}"
FROM="${4:-zt-lab-snmpsim}"; TO="${5:-zt-trapd}"
case "$FROM" in zt-lab*) ;; *) echo "solo contenedores zt-lab*" >&2; exit 2;; esac
case "$TO" in zt-trapd|zt-showcase-trapd|zt-lab*) ;; *) echo "destino no permitido" >&2; exit 2;; esac
cd "$(git rev-parse --show-toplevel)"
DEST="$(docker inspect "$TO" --format '{{with index .NetworkSettings.Networks "zt-lab-sim"}}{{.IPAddress}}{{end}}')"
[ -n "$DEST" ] || { echo "$TO no está en la red zt-lab-sim" >&2; exit 2; }
docker cp lab/traps/trapgen.py "$FROM:/tmp/trapgen.py"
docker exec -i -e SRC="$SRC" -e DEST="$DEST" -e COMMUNITY="$COMMUNITY" -e IFINDEX="$IFINDEX" "$FROM" python3 - <<'PY'
import os, socket, sys
sys.path.insert(0, "/tmp")
import trapgen
data = trapgen.build_v2c(os.environ["COMMUNITY"], trapgen.STD_TRAPS["linkDown"],
                         trapgen.link_varbinds(int(os.environ["IFINDEX"]), up=False))
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind((os.environ["SRC"], 0))
s.sendto(data, (os.environ["DEST"], 1162))
print(f"linkDown enviado desde {os.environ['SRC']} a {os.environ['DEST']}:1162 (ifIndex {os.environ['IFINDEX']})")
PY
