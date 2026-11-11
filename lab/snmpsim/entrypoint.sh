#!/usr/bin/env bash
# Start snmpsim with one IP and one community per simulated node.
#
# /etc/zt-lab/nodes.conf lines: <ip> <community> <recording path relative to /recordings>
#
# snmpsim maps SNMPv1/v2c community -> data file "<data-dir>/<community>.snmprec", so each node is
# reached with ITS OWN IP + ITS OWN community. Limitation (snmpsim 1.2.2): every IP answers every
# community, so a wrong IP/community pair returns another node's data. Always use the pair listed
# in nodes.conf. (Per-IP selection in snmpsim only works for v2c through md5-named directories,
# which is undocumented and fragile; see docs/LAB.md.)
set -euo pipefail

NODES_CONF="${NODES_CONF:-/etc/zt-lab/nodes.conf}"
DATA_DIR=/run/zt-data
CACHE_DIR=/run/zt-cache   # snmpsim index cache; rebuilt on every start so it never goes stale
IFACE="${IFACE:-eth0}"

rm -rf -- "${DATA_DIR:?}" "${CACHE_DIR:?}"
mkdir -p "$DATA_DIR" "$CACHE_DIR"
endpoints=()
declare -A seen=()
n=0
while read -r ip community recording; do
  [[ -z "${ip:-}" || "$ip" == \#* ]] && continue
  src="/recordings/$recording"
  [[ -f "$src" ]] || { echo "missing recording: $src (run make lab-fetch)" >&2; exit 1; }
  [[ -z "${seen[$community]:-}" ]] || { echo "duplicate community: $community" >&2; exit 1; }
  seen[$community]=1
  if ! ip -4 addr show dev "$IFACE" | grep -qw "inet $ip"; then
    ip addr add "$ip/24" dev "$IFACE"
  fi
  # Gratuitous ARP: the container MAC changes on every re-create, and peers (the host bridge)
  # would otherwise keep the old MAC cached for this secondary IP and drop the first packets.
  arping -q -U -c 2 -I "$IFACE" "$ip" || true
  cp "$src" "$DATA_DIR/$community.snmprec"
  endpoints+=("--agent-udpv4-endpoint=$ip:161")
  echo "node $n: $ip community=$community recording=$recording"
  n=$((n + 1))
done < "$NODES_CONF"

[[ $n -gt 0 ]] || { echo "no nodes in $NODES_CONF" >&2; exit 1; }
chown -R nobody:nogroup "$DATA_DIR" "$CACHE_DIR"

exec snmpsim-command-responder \
  --data-dir="$DATA_DIR" \
  --cache-dir="$CACHE_DIR" \
  --process-user=nobody --process-group=nogroup \
  "${endpoints[@]}" "$@"
