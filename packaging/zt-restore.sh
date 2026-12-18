#!/usr/bin/env bash
# zt-nms — restore a database backup made by zt-backup (or by install.sh before an update).
#
#   cd /opt/zt-nms && ./packaging/zt-restore.sh backups/zt-backup-20261111-023000-scheduled.dump
#
# REPLACES the current database with the backup: stops the application, recreates the database,
# restores it following the TimescaleDB procedure (timescaledb_pre_restore/post_restore) and starts
# zt-nms again; migrations then bring an older backup up to the installed version.
# Requirements: the same ZTNMS_SECRET_KEY as when the backup was made (credentials are encrypted).
set -euo pipefail

PROJECT="${ZTNMS_PROJECT:-zt-nms}"
YES=0
DUMP=""
for arg in "$@"; do
  case "$arg" in
    --yes) YES=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) DUMP="$arg" ;;
  esac
done
[[ -n "$DUMP" && -f "$DUMP" ]] || { echo "uso: $0 [--yes] <archivo.dump>" >&2; exit 2; }
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
[[ -f .env && -f docker-compose.yml ]] || { echo "ejecute desde el directorio de instalación (.env y docker-compose.yml)" >&2; exit 2; }

env_get() { sed -n "s/^$1=//p" .env | tail -1; }
DB="$(env_get ZTNMS_DB_NAME)"
USER_="$(env_get ZTNMS_DB_USER)"
[[ "$DB" =~ ^[A-Za-z_][A-Za-z0-9_]*$ && "$USER_" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] \
  || { echo "ZTNMS_DB_NAME/ZTNMS_DB_USER inválidos en .env" >&2; exit 2; }
compose() { docker compose -p "$PROJECT" "$@"; }

echo "Se reemplazará la base de datos '$DB' por: $DUMP ($(du -h "$DUMP" | cut -f1))"
if [[ $YES -ne 1 ]]; then
  read -r -p "¿Continuar? escriba RESTAURAR: " answer
  [[ "$answer" == "RESTAURAR" ]] || { echo "Cancelado."; exit 1; }
fi

echo "==> Deteniendo la aplicación (la base de datos sigue arriba)"
compose stop zt-api zt-worker zt-poller zt-trapd zt-backup >/dev/null
compose up -d --wait zt-db

psql_admin() { compose exec -T zt-db psql -X -q -v ON_ERROR_STOP=1 -U "$USER_" "$@"; }

echo "==> Recreando la base de datos"
psql_admin -d postgres -c "DROP DATABASE IF EXISTS \"$DB\" WITH (FORCE)"
psql_admin -d postgres -c "CREATE DATABASE \"$DB\" OWNER \"$USER_\""
psql_admin -d "$DB" -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()" >/dev/null

echo "==> Restaurando"
# --exit-on-error is not used: the dump re-creates extensions that already exist (harmless notices).
restore_rc=0
compose exec -T zt-db env LC_ALL=C pg_restore -U "$USER_" -d "$DB" --no-owner --no-privileges \
  < "$DUMP" 2> restore.log || restore_rc=$?
# A completed pg_restore reports a final warning with the total ignored errors.
# Do not treat an interrupted or truncated restore as success, even with an empty log.
if (( restore_rc != 0 )); then
  known="$(grep -cE '^pg_restore: error: could not execute query: ERROR: +((extension "[^"]+" already exists)|(must be owner of extension [A-Za-z0-9_]+))$' restore.log || true)"
  total="$(sed -n 's/^pg_restore: warning: errors ignored on restore: \([0-9][0-9]*\)$/\1/p' restore.log)"
  errors="$(grep -c '^pg_restore: error:' restore.log || true)"
  if [[ "$restore_rc" != 1 || "$known" == 0 || "$total" != "$known" || "$errors" != "$known" ]]; then
    echo "pg_restore falló (código $restore_rc). La aplicación sigue detenida; revise $DIR/restore.log." >&2
    exit "$restore_rc"
  fi
fi
psql_admin -d "$DB" -c "SELECT timescaledb_post_restore()" >/dev/null
# A zt-backup dump contains its own backup_run row still 'running' (the dump is taken inside that
# run): it is exactly the backup just restored, so record it as such instead of "interrupted".
base="$(basename "$DUMP")"
if [[ "$base" =~ ^zt-backup-[0-9]{8}-[0-9]{6}-[0-9]+-(scheduled|manual)\.dump$ ]]; then
  psql_admin -d "$DB" -v f="$base" -v s="$(stat -c %s "$DUMP")" <<'SQL' >/dev/null
UPDATE backup_run SET status = 'ok', filename = :'f', size_bytes = (:'s')::bigint,
       finished_at = COALESCE(finished_at, now()), error = NULL
WHERE status = 'running';
SQL
fi
count="$(psql_admin -d "$DB" -t -A -c "SELECT count(*) FROM app_user")"
echo "   Restaurado: $count usuarios."

echo "==> Iniciando zt-nms (las migraciones actualizan un respaldo de una versión anterior)"
compose up -d --wait
echo "Listo."
