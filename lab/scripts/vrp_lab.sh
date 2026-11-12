#!/usr/bin/env bash
# zt-lab-vrp: bring the Huawei VRP lab up/down (see docs/plans/lab-vrp.md). LAB ONLY.
set -euo pipefail
cd "$(dirname "$0")/../.."
NET=zt-lab-vrp-mgmt
SUBNET=172.31.20.0/24
MIN_GB=32
TOPO=lab/vrp/topology.yml

case "${1:-}" in
up)
  total_kb=$(awk '/MemTotal/{print $2}' /proc/meminfo)
  avail_kb=$(awk '/MemAvailable/{print $2}' /proc/meminfo)
  # MemTotal reports a bit less than the nominal size, so the minimum is 32 GB nominal (~31 GiB)
  if [ "$total_kb" -lt $((MIN_GB * 1024 * 1024 * 95 / 100)) ] || [ "$avail_kb" -lt $((17 * 1024 * 1024)) ]; then
    echo "zt-lab-vrp needs >= ${MIN_GB} GB RAM and ~17 GB free (total=$((total_kb/1024)) MB, free=$((avail_kb/1024)) MB)" >&2
    exit 1
  fi
  [ -e /dev/kvm ] || { echo "/dev/kvm missing: VRP VMs need KVM" >&2; exit 1; }
  for img in zt-lab/huawei_vrp:ne40e-lab zt-lab/huawei_vrp:ne40e-cx; do
    docker image inspect "$img" >/dev/null 2>&1 || { echo "missing image $img (see docs/plans/lab-vrp.md)" >&2; exit 1; }
  done
  # --internal: no route to the internet nor to the host network
  docker network inspect "$NET" >/dev/null 2>&1 || docker network create --internal --subnet "$SUBNET" "$NET" >/dev/null
  sudo containerlab deploy -t "$TOPO" --reconfigure
  ;;
down)
  sudo containerlab destroy -t "$TOPO" --cleanup
  docker network rm "$NET" >/dev/null 2>&1 || true
  ;;
*) echo "usage: $0 up|down" >&2; exit 2 ;;
esac
