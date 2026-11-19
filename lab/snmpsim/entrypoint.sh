#!/usr/bin/env bash
# Start snmpsim with one IP, one community and one independent SNMP engine per simulated node.
#
# /etc/zt-lab/nodes.conf lines: <ip> <community> <recording path relative to /recordings>
#
# Each node gets its own engine (--v3-engine-id auto ...) with its own data dir and endpoint, so a node
# answers only on its own IP and only to its own community (verified in M2). SNMPv3 nodes are served by
# zt-lab-snmpd-v3 instead: snmpsim 1.2.2 drops v3 requests with an empty context (see docs/LAB.md).
set -euo pipefail

NODES_CONF="${NODES_CONF:-/etc/zt-lab/nodes.conf}"
OVERLAY_DIR="${OVERLAY_DIR:-/recordings/overlays}"
DATA_DIR=/run/zt-data
CACHE_DIR=/run/zt-cache   # snmpsim index cache; rebuilt on every start so it never goes stale
IFACE="${IFACE:-eth0}"

rm -rf -- "${DATA_DIR:?}" "${CACHE_DIR:?}"
mkdir -p "$DATA_DIR" "$CACHE_DIR"
engines=()
declare -A seen=()
n=0
while read -r ip community recording v3spec; do
  [[ -z "${ip:-}" || "$ip" == \#* ]] && continue
  src="/recordings/$recording"
  [[ -f "$src" ]] || { echo "missing recording: $src (run make lab-fetch)" >&2; exit 1; }
  [[ -z "${seen[$ip]:-}" ]] || { echo "duplicate ip: $ip" >&2; exit 1; }
  seen[$ip]=1
  if ! ip -4 addr show dev "$IFACE" | grep -qw "inet $ip"; then
    ip addr add "$ip/24" dev "$IFACE"
  fi
  # Gratuitous ARP: the container MAC changes on every re-create, and peers (the host bridge)
  # would otherwise keep the old MAC cached for this secondary IP and drop the first packets.
  arping -q -U -c 2 -I "$IFACE" "$ip" || true
  mkdir -p "$DATA_DIR/node$n"
  cp "$src" "$DATA_DIR/node$n/$community.snmprec"
  # Optional synthetic overlay (made-up values merged over the recording, e.g. optical power).
  if [[ -f "$OVERLAY_DIR/$ip.snmprec" ]]; then
    python /usr/local/bin/zt-merge-overlay "$DATA_DIR/node$n/$community.snmprec" "$OVERLAY_DIR/$ip.snmprec"
    echo "        overlay $OVERLAY_DIR/$ip.snmprec merged"
  fi
  engines+=(--v3-engine-id auto --data-dir="$DATA_DIR/node$n" "--agent-udpv4-endpoint=$ip:161")
  # Optional 4th column v3:<user>:<auth>:<auth-key>:<priv>:<priv-key> adds a v3 user to this engine.
  # snmpsim answers v3 only with an explicit context name (= the community); used to test the
  # Reeder AES-192/256 ("-C") variants, which net-snmp's snmpd does not implement.
  if [[ -n "${v3spec:-}" && "$v3spec" != \#* ]]; then
    IFS=: read -r tag v3user v3auth v3authkey v3priv v3privkey <<<"$v3spec"
    [[ "$tag" == "v3" ]] || { echo "bad v3 spec for $ip: $v3spec" >&2; exit 1; }
    engines+=(--v3-user="$v3user" --v3-auth-proto="$v3auth" --v3-auth-key="$v3authkey"
              --v3-priv-proto="$v3priv" --v3-priv-key="$v3privkey")
    echo "        v3 user $v3user ($v3auth/$v3priv, context '$community')"
  fi
  echo "node $n: $ip community=$community recording=$recording"
  n=$((n + 1))
done < "$NODES_CONF"

[[ $n -gt 0 ]] || { echo "no nodes in $NODES_CONF" >&2; exit 1; }
chown -R nobody:nogroup "$DATA_DIR" "$CACHE_DIR"

exec snmpsim-command-responder \
  --cache-dir="$CACHE_DIR" \
  --process-user=nobody --process-group=nogroup \
  "$@" "${engines[@]}"
