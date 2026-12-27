#!/usr/bin/env bash
# Interrupted and changed updates, end to end in the isolated Docker-in-Docker server (REAL stack, REAL installer):
#
#   scripts/test_preflight_interrupt.sh resume-early|resume-migrated|changed <old bundle> <new bundle> [--keep]
#
# resume-early     the installer is killed right after it wrote inprogress.json (before the migration finished);
#                  the next run, with NO new acceptance, must resume the accepted report and finish.
# resume-migrated  the installer is killed once the database is ALREADY migrated but VERSION is still the old one;
#                  the next run must not read the migrated base as «before»: it resumes the accepted report.
# changed          (1) the accesses change after the acceptance and before the installer starts: exit 21, nothing
#                  changes; (2) they change in the window between the backup and the migration (--verify-current):
#                  exit 21, backup left, no migration, no inprogress.json; (3) a fresh report accepted afterwards
#                  lets the update finish.
# incomplete       an installation that lost .env (or docker-compose.yml) must stop with 40, create no secrets and
#                  change nothing; once the file is back the update goes through.
# resume-stale     like resume-early, but the accesses change after the cut: the resumed run must be refused (21).
# compat-migrated  OLD already enforces everything (0.21.3): no acceptance is needed; the cut comes once the base is
#                  migrated; the next run must still compare with the report taken BEFORE the migration.
# Synthetic rows only (198.18.0.0/15). Every run writes into its own directory and an rc-ledger.txt.
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

SCENARIO="${1:?usage: test_preflight_interrupt.sh <resume-early|resume-migrated|resume-stale|compat-migrated|changed|incomplete> <old bundle> <new bundle> [--keep]}"
OLD="${2:?old bundle}"
NEW="${3:?new bundle}"
KEEP="${4:-}"
BASE="${ZTNMS_PREFLIGHT_OUT:-$(mktemp -d)}"
OUT="$BASE/$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')/$SCENARIO-$(date -u +%Y%m%dT%H%M%SZ)"
[[ ! -e "$OUT" ]] || { echo "$OUT already exists: runs are never reused" >&2; exit 2; }
mkdir -p "$OUT"
LEDGER="$OUT/rc-ledger.txt"
note_rc() { printf '%s  %-40s rc=%s\n' "$(date -u +%H:%M:%S)" "$1" "$2" >> "$LEDGER"; }
[[ "$KEEP" == "--keep" ]] || trap testenv_cleanup EXIT
NEWV="$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')"
PFD=/opt/zt-nms/preflight

in_server() { docker exec "$TEST_CONTAINER" "$@"; }
psql_db() { docker exec -i "$TEST_CONTAINER" docker exec -i zt-db psql -U ztnms -d ztnms -v ON_ERROR_STOP=1 -Atq "$@"; }
installer() { local rc=0 log="$1"; shift; testenv_install "$NEW" "$@" >"$log" 2>&1 || rc=$?; note_rc "installer $(basename "$log") ($*)" "$rc"; return "$rc"; }
untouched() { # what must NOT change while an update is refused before the migration
  { in_server sha256sum /opt/zt-nms/.env; in_server cat /opt/zt-nms/VERSION
    psql_db -c "select version_num from alembic_version order by 1"
    in_server docker inspect zt-api zt-poller zt-trapd --format '{{.Name}} {{.Image}}'; } | sha256sum | cut -d' ' -f1
}
kill_installer() { in_server sh -c 'pkill -KILL -f "[i]nstall.sh --non-interactive"; pkill -KILL -f "[d]ocker compose"; pkill -KILL -f "[d]ocker-compose"; true'; }

testenv_start
rc=0
out="$(testenv_install "$OLD" --web-port "$TEST_WEB_PORT")" || rc=$?
[[ $rc -eq 0 ]] || { printf '%s\n' "$out" | sed '/^Contraseña temporal:/d'; exit "$rc"; }
testenv_wait_ready
log "seeding synthetic nodes on $(basename "$OLD") ($SCENARIO)"
if [[ "$SCENARIO" == compat-migrated ]]; then
psql_db <<'SQL'
insert into site (name) values ('s-lab');
insert into cli_credential (name, username, secret_enc) values ('lab-cli', 'u', '\x00');
insert into cli_credential_link (scope, scope_id, credential_id) select 'default', 0, id from cli_credential;
insert into snmp_credential (name, version, secret_enc, use_for_traps) values ('lab-shared', 'v2c', '\x00', true);
insert into app_setting (key, value, description) select 'snmp.default_credential_id', to_jsonb(id), 'default' from snmp_credential;
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.1'::inet, 'acsr', 'ssh', 'ATN-01' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.2'::inet, 'acsr', 'ssh', 'ATN-02' from site where name = 's-lab';
insert into ssh_host_key (node_id, port, fingerprint, state, source) select id, 22, 'SHA256:lab-' || id, 'trusted', 'approved' from node where mgmt_ip = '198.18.0.1';
SQL
else
psql_db <<'SQL'
insert into site (name) values ('s-lab');
insert into cli_credential (name, username, secret_enc) values ('lab-cli', 'u', '\x00');
insert into cli_credential_link (scope, scope_id, credential_id) select 'default', 0, id from cli_credential;
insert into snmp_credential (name, version, secret_enc, use_for_traps) values
  ('lab-shared', 'v2c', '\x00', true), ('lab-own', 'v2c', '\x00', false);
insert into app_setting (key, value, description)
  select 'snmp.default_credential_id', to_jsonb(id), 'default' from snmp_credential where name = 'lab-shared';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.1'::inet, 'acsr', 'ssh',    'ATN-01' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.2'::inet, 'acsr', 'ssh',    'ATN-02' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.3'::inet, 'acsr', 'telnet', 'ATN-03' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name, snmp_credential_id)
  select s.id, '198.18.0.4'::inet, 'acsr', 'ssh', 'ATN-04', c.id from site s, snmp_credential c where s.name = 's-lab' and c.name = 'lab-own';
-- the transition covers the four nodes that exist now and ends in the future
insert into app_setting (key, value, description) values
  ('ssh.hostkey_report_until', to_jsonb((current_date + 30)::text), 'transition'),
  ('ssh.hostkey_report_max_node', to_jsonb((select max(id) from node)), 'transition');
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.5'::inet, 'acsr', 'ssh', 'ATN-05' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.6'::inet, 'acsr', 'ssh', 'ATN-06' from site where name = 's-lab';
insert into ssh_host_key (node_id, port, fingerprint, state, source)
  select id, 22, 'SHA256:lab-' || id, 'trusted', 'approved' from node where mgmt_ip in ('198.18.0.1', '198.18.0.4', '198.18.0.6');
insert into ssh_host_key (node_id, port, fingerprint, state, source)
  select id, 22, 'SHA256:otra-' || id, 'pending', 'observed' from node where mgmt_ip = '198.18.0.6';
SQL
fi

rc=0; installer "$OUT/preflight.json" --preflight --format json || rc=$?
want=20; [[ "$SCENARIO" == compat-migrated ]] && want=0
[[ $rc -eq $want ]] || { cat "$OUT/preflight.json"; echo "expected $want from the preflight" >&2; exit 1; }
rid="$(python3 -c 'import json,sys; t=open(sys.argv[1]).read(); print(json.loads(t[t.index("{"):t.rindex("}")+1])["report_id"])' "$OUT/preflight.json")"
log "report id $rid"
rev_old="$(psql_db -c "select version_num from alembic_version")"
add_loss_node() { psql_db -c "insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.$1'::inet, 'acsr', 'telnet', 'ATN-$1' from site where name = 's-lab'"; }
finish_check() { # after a finished update: foreseen losses == accepted ones, no unexpected loss, marker gone
  local logf="$1"
  grep -q "Pérdidas previstas" "$logf" || { echo "no after-update comparison" >&2; exit 1; }
  ! grep -q "Pérdidas inesperadas.*: [1-9]" "$logf" || { echo "unexpected loss" >&2; exit 1; }
  in_server cat /opt/zt-nms/VERSION | grep -q "$NEWV"
  in_server test ! -e "$PFD/inprogress.json" || { echo "inprogress.json left behind" >&2; exit 1; }
  [[ "$(psql_db -c "select version_num from alembic_version")" != "$rev_old" ]] || { echo "database not migrated" >&2; exit 1; }
}

case "$SCENARIO" in
resume-early|resume-migrated|resume-stale|compat-migrated)
  ACKARG=(--ack-impact "$rid"); [[ "$SCENARIO" == compat-migrated ]] && ACKARG=()
  log "1. accepted update, cut by force ($SCENARIO)"
  ( installer "$OUT/update-1.log" --web-port "$TEST_WEB_PORT" "${ACKARG[@]}" || true ) &
  bg=$!
  hit=""
  for _ in $(seq 1 600); do
    if [[ "$SCENARIO" == resume-early || "$SCENARIO" == resume-stale ]]; then
      in_server test -f "$PFD/inprogress.json" 2>/dev/null && hit=1
    else
      [[ "$(psql_db -c "select version_num from alembic_version" 2>/dev/null || true)" != "$rev_old" && \
         -n "$(psql_db -c "select version_num from alembic_version" 2>/dev/null || true)" ]] && in_server test -f "$PFD/inprogress.json" && hit=1
    fi
    [[ -n "$hit" ]] && break
    sleep 0.2
  done
  [[ -n "$hit" ]] || { echo "the cut point was never reached" >&2; kill_installer; exit 1; }
  kill_installer; wait "$bg" || true
  note_rc "cut ($SCENARIO)" 0
  sleep 15   # let anything the daemon already started settle; the installer itself is gone
  echo "state after the cut:" | tee "$OUT/after-cut.txt"
  { echo "VERSION: $(in_server cat /opt/zt-nms/VERSION)"
    echo "alembic: $(psql_db -c 'select version_num from alembic_version' 2>&1 | tr '\n' ' ')"
    echo "inprogress: $(in_server cat $PFD/inprogress.json 2>&1)"; } | tee -a "$OUT/after-cut.txt"
  in_server test -f "$PFD/inprogress.json" || { echo "inprogress.json missing after the cut" >&2; exit 1; }
  in_server cat /opt/zt-nms/VERSION | grep -q "$NEWV" && { echo "the cut came too late: VERSION already new" >&2; exit 1; }
  if [[ "$SCENARIO" == resume-migrated || "$SCENARIO" == compat-migrated ]]; then
    [[ "$(psql_db -c "select version_num from alembic_version")" != "$rev_old" ]] || { echo "base not migrated at the cut" >&2; exit 1; }
  fi
  ack_sha="$(in_server sha256sum "$PFD/ack-$rid.json" 2>/dev/null | cut -d' ' -f1 || true)"
  if [[ "$SCENARIO" == resume-stale ]]; then
    # a cut during «compose up» can leave the database stopped: start ONLY it, as the operator would
    in_server sh -c 'cd /opt/zt-nms && docker compose -p zt-nms up -d --wait zt-db' >/dev/null 2>&1 || true
    add_loss_node 8
    rc=0; installer "$OUT/update-2.log" --web-port "$TEST_WEB_PORT" || rc=$?
    echo "   exit code: $rc (21 expected: the accepted report no longer describes the state)"
    in_server cat /opt/zt-nms/VERSION | grep -q "$NEWV" && { echo "DEFECT F-02 CONFIRMED: the resumed update went through with changed accesses (rc=$rc)" >&2; note_rc "F-02 confirmed" "$rc"; exit 1; }
    [[ $rc -eq 21 ]] || { tail -30 "$OUT/update-2.log"; echo "expected 21, got $rc" >&2; exit 1; }
    note_rc "test process" 0; log "PASS ($SCENARIO)"; exit 0
  fi
  log "2. run again WITHOUT --ack-impact: must resume the accepted report"
  rc=0; installer "$OUT/update-2.log" --web-port "$TEST_WEB_PORT" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 0 ]] || { tail -50 "$OUT/update-2.log"; exit 1; }
  testenv_wait_ready
  if [[ "$SCENARIO" == resume-migrated || "$SCENARIO" == compat-migrated ]]; then
    want="Se retoma la actualización interrumpida del informe aceptado $rid"  # the migration had started
  else
    want="Se retoma la actualización interrumpida del informe aceptado $rid|Actualización interrumpida antes de migrar \(informe $rid\)"
  fi
  grep -Eq "$want" "$OUT/update-2.log" || { echo "DEFECT: the interrupted update was not recognised" >&2; tail -20 "$OUT/update-2.log"; exit 1; }
  finish_check "$OUT/update-2.log"
  [[ "$SCENARIO" == compat-migrated ]] || [[ "$(in_server sha256sum "$PFD/ack-$rid.json" | cut -d' ' -f1)" == "$ack_sha" ]] || { echo "the acceptance was rewritten" >&2; exit 1; }
  log "3. the comparison shows the accepted losses and nothing else"
  grep -E "Pérdidas previstas|Pérdidas inesperadas" "$OUT/update-2.log" | tee "$OUT/comparison.txt"
  ;;
changed)
  before="$(untouched)"
  log "1. access changes AFTER the acceptance and BEFORE the installer: refused with 21"
  add_loss_node 8
  rc=0; installer "$OUT/update-1.log" --web-port "$TEST_WEB_PORT" --ack-impact "$rid" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 21 ]] || { tail -30 "$OUT/update-1.log"; echo "expected 21" >&2; exit 1; }
  [[ "$(untouched)" == "$before" ]] || { echo "a refused update changed the installation" >&2; exit 1; }
  in_server test ! -e "$PFD/inprogress.json"
  psql_db -c "delete from node where mgmt_ip = '198.18.0.8'"
  [[ "$(untouched)" == "$before" ]]
  log "2. access changes in the window between the backup and the migration"
  ( installer "$OUT/update-2.log" --web-port "$TEST_WEB_PORT" --ack-impact "$rid" || true ) &
  bg=$!
  hit=""
  for _ in $(seq 1 900); do
    if in_server sh -c 'ls /opt/zt-nms/backups/ztnms-*.dump >/dev/null 2>&1'; then hit=1; break; fi
    sleep 0.1
  done
  [[ -n "$hit" ]] || { echo "the backup was never seen" >&2; kill_installer; exit 1; }
  add_loss_node 9
  wait "$bg" || true
  rc="$(grep -E 'installer update-2.log' "$LEDGER" | sed 's/.*rc=//')"
  echo "   exit code: $rc"
  [[ "$rc" == 21 ]] || { tail -30 "$OUT/update-2.log"; echo "expected 21 from --verify-current" >&2; exit 1; }
  grep -q "No se migró nada: el respaldo de este intento quedó en" "$OUT/update-2.log" || { echo "wrong stop point" >&2; exit 1; }
  in_server sh -c 'ls -l /opt/zt-nms/backups/' | tee "$OUT/backups.txt"
  in_server test ! -e "$PFD/inprogress.json" || { echo "inprogress.json written" >&2; exit 1; }
  [[ "$(psql_db -c "select version_num from alembic_version")" == "$rev_old" ]] || { echo "the base was migrated" >&2; exit 1; }
  in_server cat /opt/zt-nms/VERSION | grep -q "$NEWV" && { echo "VERSION moved" >&2; exit 1; }
  log "3. a fresh report, accepted, lets the update finish"
  rc=0; installer "$OUT/preflight-2.json" --preflight --format json || rc=$?
  [[ $rc -eq 20 ]] || { echo "expected 20" >&2; exit 1; }
  rid="$(python3 -c 'import json,sys; t=open(sys.argv[1]).read(); print(json.loads(t[t.index("{"):t.rindex("}")+1])["report_id"])' "$OUT/preflight-2.json")"
  rc=0; installer "$OUT/update-3.log" --web-port "$TEST_WEB_PORT" --ack-impact "$rid" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 0 ]] || { tail -40 "$OUT/update-3.log"; exit 1; }
  testenv_wait_ready
  finish_check "$OUT/update-3.log"
  ;;
incomplete)
  log "1. .env lost (docker-compose.yml, VERSION and the data volume are still there): refused with 40"
  env_sha="$(in_server sha256sum /opt/zt-nms/.env | cut -d' ' -f1)"
  in_server mv /opt/zt-nms/.env /opt/zt-nms/.env.lost
  rc=0; installer "$OUT/incomplete-1.log" --web-port "$TEST_WEB_PORT" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 40 ]] || { tail -20 "$OUT/incomplete-1.log"; echo "expected 40" >&2; exit 1; }
  in_server test ! -e /opt/zt-nms/.env || { echo "a new .env was generated" >&2; exit 1; }
  grep -q "está incompleta" "$OUT/incomplete-1.log"
  in_server mv /opt/zt-nms/.env.lost /opt/zt-nms/.env
  log "2. docker-compose.yml lost, .env and VERSION present: refused with 40"
  in_server mv /opt/zt-nms/docker-compose.yml /opt/zt-nms/docker-compose.lost
  rc=0; installer "$OUT/incomplete-2.log" --web-port "$TEST_WEB_PORT" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 40 ]] || { tail -20 "$OUT/incomplete-2.log"; echo "expected 40" >&2; exit 1; }
  in_server test ! -e /opt/zt-nms/docker-compose.yml || { echo "a compose file was generated" >&2; exit 1; }
  in_server mv /opt/zt-nms/docker-compose.lost /opt/zt-nms/docker-compose.yml
  [[ "$(in_server sha256sum /opt/zt-nms/.env | cut -d' ' -f1)" == "$env_sha" ]] || { echo ".env changed" >&2; exit 1; }
  [[ "$(psql_db -c "select version_num from alembic_version")" == "$rev_old" ]] || { echo "the base changed" >&2; exit 1; }
  log "3. with the files back the same installer proceeds (needs the acceptance: the seeded losses)"
  rc=0; installer "$OUT/incomplete-3.log" --web-port "$TEST_WEB_PORT" --ack-impact "$rid" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 0 ]] || { tail -30 "$OUT/incomplete-3.log"; exit 1; }
  testenv_wait_ready
  finish_check "$OUT/incomplete-3.log"
  ;;
*) echo "unknown scenario $SCENARIO" >&2; exit 2;;
esac
note_rc "test process" 0
log "PASS ($SCENARIO): outputs in $OUT"
