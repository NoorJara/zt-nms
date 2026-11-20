#!/usr/bin/env bash
# Start the persistent demo against the existing simulators (development only).
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."

action="${1:-up}"
case "$action" in up|status|config) ;; *) printf 'Usage: %s [up|status|config]\n' "$0" >&2; exit 2 ;; esac
settings="lab/.env.operator-demo"
compose=(docker compose --env-file "$settings" -f lab/docker-compose.demo.yml -p zt-operator-demo)
if [[ "$action" == up ]]; then
    # Prevent concurrent bootstraps from generating different storage keys.
    exec 9>>lab/.env.operator-demo.lock
    flock 9
    if [[ ! -s "$settings" ]]; then
        (set -o noclobber
         printf 'DEMO_DB_PASSWORD=%s\nDEMO_SECRET_KEY=%s\n' \
             "$(openssl rand -hex 24)" "$(openssl rand -base64 32 | tr '+/' '-_')" > "$settings")
    fi
    # The simulators already have their own lifecycle. Avoid recreating them.
    if [[ $(docker inspect --format '{{.State.Health.Status}}' zt-lab-topo) != healthy ]]; then
        printf 'Start the existing zt-lab-topo simulator and wait until healthy.\n' >&2
        exit 1
    fi
    unset DEMO_DB_PASSWORD DEMO_SECRET_KEY
    "${compose[@]}" up --wait
    "${compose[@]}" exec -T demo-api python /opt/ztnms/seed_lab_topo.py --credentials-only
    # The credential output stays in a local ignored file with mode 0600.
    "${compose[@]}" exec -T demo-api ztnms create-admin --username lab-operador --if-none \
        >> lab/.env.operator-demo-login
    printf 'http://127.0.0.1:8496/ · first login: lab/.env.operator-demo-login\n'
elif [[ "$action" == config ]]; then
    unset DEMO_DB_PASSWORD DEMO_SECRET_KEY
    "${compose[@]}" config --quiet
else
    unset DEMO_DB_PASSWORD DEMO_SECRET_KEY
    "${compose[@]}" ps --all
fi
