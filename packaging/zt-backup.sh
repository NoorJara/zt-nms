#!/usr/bin/env bash
# zt-nms — database backups (service zt-backup, ADR-027 D2). Runs inside the DATABASE image so that
# pg_dump always has the same version as the server. Every ZTNMS_BACKUP_POLL_S seconds it:
#   1. runs the daily backup once ZTNMS_BACKUP_TIME (HH:MM, time zone TZ) has passed today,
#   2. runs the backups requested from the web ("Respaldar ahora": backup_run rows 'requested'),
#   3. keeps the newest ZTNMS_BACKUP_KEEP successful backups and deletes older files ('pruned'),
#   4. writes a heartbeat to app_setting 'backup.heartbeat' (shown by the web).
# Files: /backups/zt-backup-<YYYYmmdd-HHMMSS>-<run id>-<scheduled|manual>.dump (pg_dump -Fc). Only files with
# that prefix are ever deleted (the installer's pre-update dumps are left alone).
# ZTNMS_BACKUP_ONCE=1 processes what is due and exits (tests).
set -uo pipefail
umask 077  # dumps hold password hashes and encrypted secrets

DIR="${ZTNMS_BACKUP_DIR_IN_CONTAINER:-/backups}"
TIME="${ZTNMS_BACKUP_TIME:-02:30}"
KEEP="${ZTNMS_BACKUP_KEEP:-7}"
POLL="${ZTNMS_BACKUP_POLL_S:-20}"
ONCE="${ZTNMS_BACKUP_ONCE:-0}"
export PGHOST="${ZTNMS_BACKUP_DB_HOST:-zt-db}" PGPORT="${ZTNMS_BACKUP_DB_PORT:-5432}"
export PGUSER="${ZTNMS_DB_USER:?}" PGPASSWORD="${ZTNMS_DB_PASSWORD:?}" PGDATABASE="${ZTNMS_DB_NAME:?}"
export PGAPPNAME=zt-nms-backup PGCONNECT_TIMEOUT=10
ALIVE=/tmp/zt-backup.alive
FILE_RE='^zt-backup-[0-9]{8}-[0-9]{6}-[0-9]+-(scheduled|manual)\.dump$'

log() {  # log <level> <event> [message] — one JSON line, like the rest of zt-nms
  local msg="${3:-}"
  msg="${msg//\\/\\\\}"; msg="${msg//\"/\\\"}"; msg="$(printf '%s' "$msg" | tr '\n\r\t' '   ')"
  printf '{"role": "backup", "level": "%s", "event": "%s", "message": "%s", "timestamp": "%s"}\n' \
    "$1" "$2" "$msg" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}

[[ "$TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || { log error invalid_config "ZTNMS_BACKUP_TIME=$TIME (use HH:MM)"; exit 2; }
[[ "$KEEP" =~ ^[1-9][0-9]{0,2}$ ]] || { log error invalid_config "ZTNMS_BACKUP_KEEP=$KEEP (1..999)"; exit 2; }
[[ "$POLL" =~ ^[1-9][0-9]*$ ]] || { log error invalid_config "ZTNMS_BACKUP_POLL_S=$POLL"; exit 2; }

sql() {  # sql [-v name=value ...] < script — quiet, tuples only, stops on error
  psql -X -q -t -A -v ON_ERROR_STOP=1 "$@"
}

writable() {
  local probe="$DIR/.zt-backup-write-test"
  touch "$probe" 2>/dev/null && rm -f "$probe"
}

heartbeat() {
  local ok="$1" free
  # free space of the backup folder, which may live on another disk than the application's
  free="$(df -P "$DIR" 2>/dev/null | awk 'NR==2 && $2>0 {printf "%.1f", 100*$4/$2}')" || free=""
  sql -v t="$TIME" -v k="$KEEP" -v z="${TZ:-UTC}" -v w="$ok" -v f="${free:-100}" <<'SQL' >/dev/null || true
INSERT INTO app_setting (key, value, description, updated_at)
VALUES ('backup.heartbeat',
        jsonb_build_object('at', now(), 'time', :'t', 'keep', (:'k')::int, 'tz', :'z',
                           'writable', (:'w')::boolean, 'free_pct', (:'f')::float),
        'Estado del servicio zt-backup (lo escribe el servicio)', now())
ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
SQL
  touch "$ALIVE"
}

run_backup() {  # run_backup <id> <kind>
  local id="$1" kind="$2" stamp file err size
  stamp="$(date +%Y%m%d-%H%M%S)"
  file="zt-backup-$stamp-$id-$kind.dump"
  err="$(mktemp)"
  log info backup_started "id=$id kind=$kind file=$file"
  # keep beating while a large database is dumped, or the web would call the service dead
  ( while sleep 30; do heartbeat true; done ) >/dev/null 2>&1 &
  local beat=$!
  if pg_dump -Fc --no-password -f "$DIR/.$file.partial" 2>"$err" && mv "$DIR/.$file.partial" "$DIR/$file"; then
    size="$(stat -c %s "$DIR/$file")"
    sql -v id="$id" -v f="$file" -v s="$size" <<'SQL' >/dev/null
UPDATE backup_run SET status = 'ok', finished_at = now(), filename = :'f', size_bytes = (:'s')::bigint
WHERE id = (:'id')::int;
SQL
    log info backup_ok "id=$id file=$file bytes=$size"
  else
    rm -f "$DIR/.$file.partial"
    local msg; msg="$(tail -c 500 "$err")"
    sql -v id="$id" -v e="${msg:-pg_dump falló}" <<'SQL' >/dev/null
UPDATE backup_run SET status = 'error', finished_at = now(), error = :'e' WHERE id = (:'id')::int;
SQL
    log error backup_failed "id=$id $msg"
  fi
  kill "$beat" 2>/dev/null || true
  wait "$beat" 2>/dev/null || true
  rm -f "$err"
}

prune() {
  local id file
  while IFS='|' read -r id file; do
    [[ -n "$id" ]] || continue
    if [[ "$file" =~ $FILE_RE ]]; then
      rm -f -- "$DIR/$file"
    fi
    sql -v id="$id" <<'SQL' >/dev/null
UPDATE backup_run SET status = 'pruned' WHERE id = (:'id')::int;
SQL
    log info backup_pruned "id=$id file=$file"
  done < <(sql -v k="$KEEP" <<'SQL'
SELECT id, filename FROM backup_run WHERE status = 'ok'
ORDER BY finished_at DESC, id DESC OFFSET (:'k')::int;
SQL
)
}

claim_requested() {
  sql <<'SQL'
UPDATE backup_run SET status = 'running', started_at = now()
WHERE id = (SELECT id FROM backup_run WHERE status = 'requested' ORDER BY id LIMIT 1
            FOR UPDATE SKIP LOCKED)
RETURNING id;
SQL
}

claim_scheduled() {
  local today now
  today="$(date +%F)"; now="$(date +%H:%M)"
  [[ "$now" < "$TIME" ]] && return 0
  sql -v d="$today" <<'SQL'
INSERT INTO backup_run (kind, status, scheduled_for, started_at)
VALUES ('scheduled', 'running', (:'d')::date, now())
ON CONFLICT (scheduled_for) DO NOTHING
RETURNING id;
SQL
}

fail_requested() {  # the directory is not writable: tell the web instead of failing silently
  sql -v e="$1" <<'SQL' >/dev/null || true
UPDATE backup_run SET status = 'error', finished_at = now(), error = :'e' WHERE status = 'requested';
SQL
}

# --- start -----------------------------------------------------------------------------------
log info backup_service_started "time=$TIME tz=${TZ:-UTC} keep=$KEEP dir=$DIR"
until sql <<<"SELECT to_regclass('public.backup_run') IS NOT NULL" 2>/dev/null | grep -qx t; do
  log info waiting_for_database "backup_run table not ready yet"
  [[ "$ONCE" == 1 ]] && exit 1
  sleep 5
done
sql <<'SQL' >/dev/null
UPDATE backup_run SET status = 'error', finished_at = now(),
       error = 'Interrumpido: el servicio de respaldos se reinició durante el respaldo'
WHERE status = 'running';
SQL

while true; do
  if writable; then
    heartbeat true
    id="$(claim_scheduled)"; [[ -n "$id" ]] && run_backup "$id" scheduled
    while id="$(claim_requested)" && [[ -n "$id" ]]; do run_backup "$id" manual; done
    prune
  else
    heartbeat false
    fail_requested "El directorio de respaldos no es escribible por el servicio (uid $(id -u))."
    log error backup_dir_not_writable "$DIR (uid $(id -u))"
  fi
  [[ "$ONCE" == 1 ]] && exit 0
  sleep "$POLL"
done
