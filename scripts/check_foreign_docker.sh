#!/usr/bin/env bash
# Snapshot / compare Docker resources that do NOT belong to zt-nms (prefix "zt-").
# Usage:
#   scripts/check_foreign_docker.sh snapshot <file>   # save current state
#   scripts/check_foreign_docker.sh compare  <file>   # compare current state with a snapshot
# Read-only: only runs `docker ... ls/inspect`.
set -euo pipefail

state() {
  echo "## containers (name id image status-started)"
  docker ps -a --format '{{.Names}}' | grep -v '^zt-' | sort | while read -r name; do
    docker inspect --format '{{.Name}} {{.Id}} {{.Config.Image}} {{.State.Status}} {{.State.StartedAt}}' "$name"
  done
  echo "## networks"
  docker network ls --format '{{.Name}} {{.ID}}' | grep -v '^zt-' | sort
  echo "## volumes"
  docker volume ls --format '{{.Name}}' | grep -v '^zt-' | sort
  echo "## images"
  docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -v '^zt-' | sort
}

cmd="${1:-}"; file="${2:-}"
[[ -n "$cmd" && -n "$file" ]] || { echo "usage: $0 snapshot|compare <file>" >&2; exit 2; }

case "$cmd" in
  snapshot) state > "$file"; echo "snapshot saved: $file" ;;
  compare)
    # Every pre-existing foreign resource must still exist unchanged (same id, same start time).
    # New lines (e.g. base images pulled for zt-nms) are reported but are not a failure.
    current="$(state)"
    missing="$(comm -23 <(sort "$file") <(sort <<<"$current"))"
    added="$(comm -13 <(sort "$file") <(sort <<<"$current"))"
    [[ -n "$added" ]] && { echo "info: new non-zt entries (not a failure):"; sed 's/^/  + /' <<<"$added"; }
    if [[ -n "$missing" ]]; then
      echo "FAIL: foreign Docker resources removed or changed:" >&2
      sed 's/^/  - /' <<<"$missing" >&2; exit 1
    fi
    echo "OK: foreign Docker resources unchanged" ;;
  *) echo "unknown command: $cmd" >&2; exit 2 ;;
esac
