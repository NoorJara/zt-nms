#!/usr/bin/env bash
# zt-nms — restore a database backup made by zt-backup (or by install.sh before an update).
#
#   cd /opt/zt-nms && ./packaging/zt-restore.sh backups/zt-backup-20261111-023000-scheduled.dump
#
# REPLACES the current database with the backup: restores it into a new database next to the current
# one (TimescaleDB procedure: timescaledb_pre_restore/post_restore), then stops the application, swaps
# the two by renaming (the previous database is kept as <name>_prev_<date>) and starts zt-nms again; migrations then bring an older backup up to the installed version.
# Before touching anything the whole backup is read (an empty, foreign or truncated file is refused
# and the current database stays as it is). Every web session is closed afterwards: a session that
# was revoked after the backup was made must not come back with it.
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
# the path the operator named, made absolute BEFORE the change of directory below: a relative name
# would otherwise point to another file (or to none) once the script is in the installation (A1-03)
DUMP="$(readlink -f -- "$DUMP")"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"
[[ -f .env && -f docker-compose.yml ]] || { echo "ejecute desde el directorio de instalación (.env y docker-compose.yml)" >&2; exit 2; }

env_get() { sed -n "s/^$1=//p" .env | tail -1; }
DB="$(env_get ZTNMS_DB_NAME)"
USER_="$(env_get ZTNMS_DB_USER)"
[[ "$DB" =~ ^[A-Za-z_][A-Za-z0-9_]*$ && "$USER_" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] \
  || { echo "ZTNMS_DB_NAME/ZTNMS_DB_USER inválidos en .env" >&2; exit 2; }
# the maintenance connections go to the `postgres` database: the application's must be another one
case "$DB" in postgres|template0|template1) echo "ZTNMS_DB_NAME no puede ser '$DB' (base de mantenimiento)" >&2; exit 2 ;; esac
compose() { docker compose -p "$PROJECT" "$@"; }

compose up -d --wait zt-db >/dev/null
psql_admin() { compose exec -T zt-db psql -X -q -v ON_ERROR_STOP=1 -U "$USER_" "$@"; }

# Read the whole archive (no database involved) BEFORE anything is stopped or dropped: an empty file,
# one that is not a PostgreSQL archive or a truncated one fails here and the current data stays (A1-02).
echo "==> Comprobando que el respaldo se puede leer (la base actual no se toca)"
# Hold the file open: the archive that is checked is the one restored, even if the path is renamed
# or replaced while the confirmation waits (a second open of the path would not be the same file).
exec 3< "$DUMP" || { echo "No se puede abrir el respaldo: no se modificó nada." >&2; exit 3; }
SNAP=/proc/self/fd/3
if [[ ! -s "$SNAP" ]] || ! compose exec -T zt-db env LC_ALL=C pg_restore -f /dev/null < "$SNAP" 2>"$DIR/restore-check.log"; then
  echo "El respaldo no se puede leer (vacío, de otro formato o incompleto): no se modificó nada." >&2
  echo "Detalle: $DIR/restore-check.log" >&2
  exit 3
fi
rm -f "$DIR/restore-check.log"

# A previous run killed in the middle of the swap (SIGKILL, power loss) can leave NO database with the
# application's name, or one closed to connections. Heal that first: the newest `_prev_` database is the
# original and goes back to its name; connections are allowed again. Nothing else is touched.
heal_interrupted_swap() {
  local present name rest prev="" tail_re='^[0-9]{14}$' prefix="${DB:0:40}_prev_"
  present="$(psql_admin -d postgres -t -A -c "SELECT count(*) FROM pg_database WHERE datname='$DB'")"
  if [[ "$present" == "0" ]]; then
    if (( ${#DB} > 40 )); then
      echo "No existe la base '$DB' y su nombre es demasiado largo para reconocer la copia con seguridad: renombre a mano la copia '_prev_' más reciente." >&2
      exit 5
    fi
    # No SQL pattern matching: `_` and `%` in a name are ordinary characters. The names are listed and
    # compared here, and only `<base>_prev_<14 digits>` is accepted (the newest one).
    while IFS= read -r name; do
      [[ "$name" == "$prefix"* ]] || continue
      rest="${name#"$prefix"}"
      [[ "$rest" =~ $tail_re ]] || continue
      [[ -z "$prev" || "$name" > "$prev" ]] && prev="$name"
    done < <(psql_admin -d postgres -t -A -c "SELECT datname FROM pg_database")
    if [[ -n "$prev" ]]; then
      echo "==> Una restauración anterior quedó a medias: se devuelve '$prev' a su nombre '$DB'" >&2
      psql_admin -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$prev' AND pid <> pg_backend_pid()" >/dev/null 2>&1 || true
      psql_admin -d postgres -c "ALTER DATABASE \"$prev\" RENAME TO \"$DB\"" \
        || { echo "No se pudo devolver '$prev'; renómbrela a mano a '$DB' antes de seguir." >&2; exit 5; }
    else
      echo "No existe la base '$DB' ni una copia '_prev_': revise el servidor antes de restaurar." >&2
      exit 5
    fi
  fi
  # only reopen connections when they are closed (a killed swap leaves them closed)
  if [[ "$(psql_admin -d postgres -t -A -c "SELECT datallowconn FROM pg_database WHERE datname='$DB'")" == "f" ]]; then
    psql_admin -d postgres -c "ALTER DATABASE \"$DB\" ALLOW_CONNECTIONS true" >/dev/null 2>&1 || true
  fi
}
heal_interrupted_swap

# The backup is restored into a NEW database next to the current one; the application keeps running
# until it is complete and checked. Only then the two are swapped by renaming, and the previous one is
# kept under its new name. A failure at any point before the swap leaves the installation untouched.
# Names are built to stay under PostgreSQL's 63-byte limit (a longer one is silently truncated and could
# equal the current database) and are unique per run, so a database that already exists is never reused.
TAG="$(date +%Y%m%d%H%M%S)"
STAGE="${DB:0:36}_rn_${TAG}_$$"
PREV="${DB:0:40}_prev_${TAG}"
[[ "$STAGE" != "$DB" && "$PREV" != "$DB" && "$STAGE" != "$PREV" ]] || { echo "nombres de base incoherentes" >&2; exit 2; }
STAGE_CREATED=0
drop_stage() {
  # only a database THIS run created is ever dropped
  (( STAGE_CREATED == 1 )) || return 0
  psql_admin -d postgres -c "DROP DATABASE IF EXISTS \"$STAGE\" WITH (FORCE)" >/dev/null 2>&1 || true
}
fail_untouched() {
  echo "$1 No se tocó la base actual ni la aplicación; revise $DIR/restore.log." >&2
  drop_stage
  exit "${2:-1}"
}

echo "==> Restaurando en una base nueva ('$STAGE'); la actual y la aplicación siguen como están"
psql_admin -d postgres -c "CREATE DATABASE \"$STAGE\" OWNER \"$USER_\"" || fail_untouched "No se pudo crear la base de preparación."
STAGE_CREATED=1
psql_admin -d "$STAGE" -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()" >/dev/null \
  || fail_untouched "No se pudo preparar TimescaleDB."
# --exit-on-error is not used: the dump re-creates extensions that already exist (harmless notices).
restore_rc=0
compose exec -T zt-db env LC_ALL=C pg_restore -U "$USER_" -d "$STAGE" --no-owner --no-privileges \
  < "$SNAP" 2> restore.log || restore_rc=$?
# A completed pg_restore reports a final warning with the total ignored errors.
# Do not treat an interrupted or truncated restore as success, even with an empty log.
if (( restore_rc != 0 )); then
  known="$(grep -cE '^pg_restore: error: could not execute query: ERROR: +((extension "[^"]+" already exists)|(must be owner of extension [A-Za-z0-9_]+))$' restore.log || true)"
  total="$(sed -n 's/^pg_restore: warning: errors ignored on restore: \([0-9][0-9]*\)$/\1/p' restore.log)"
  errors="$(grep -c '^pg_restore: error:' restore.log || true)"
  if [[ "$restore_rc" != 1 || "$known" == 0 || "$total" != "$known" || "$errors" != "$known" ]]; then
    fail_untouched "pg_restore falló (código $restore_rc)." "$restore_rc"
  fi
fi
psql_admin -d "$STAGE" -c "SELECT timescaledb_post_restore()" >/dev/null || fail_untouched "timescaledb_post_restore falló."
# A zt-backup dump contains its own backup_run row still 'running' (the dump is taken inside that
# run): it is exactly the backup just restored, so record it as such instead of "interrupted".
base="$(basename "$DUMP")"
if [[ "$base" =~ ^zt-backup-[0-9]{8}-[0-9]{6}-[0-9]+-(scheduled|manual)\.dump$ ]]; then
  psql_admin -d "$STAGE" -v f="$base" -v s="$(stat -L -c %s "$SNAP")" <<'SQL' >/dev/null || fail_untouched "No se pudo registrar el respaldo."
UPDATE backup_run SET status = 'ok', filename = :'f', size_bytes = (:'s')::bigint,
       finished_at = COALESCE(finished_at, now()), error = NULL
WHERE status = 'running';
SQL
fi
# the backup carries the sessions that were open when it was made: close all of them, so a session
# revoked afterwards (or one of a compromised account) cannot work again (A1-05)
psql_admin -d "$STAGE" <<'SQL' >/dev/null || fail_untouched "No se pudieron cerrar las sesiones."
DO $$ BEGIN
  IF to_regclass('user_session') IS NOT NULL THEN DELETE FROM user_session; END IF;
END $$;
SQL
echo "   Las sesiones web se cerrarán: cada usuario debe iniciar sesión de nuevo."
count="$(psql_admin -d "$STAGE" -t -A -c "SELECT count(*) FROM app_user")" || fail_untouched "La base restaurada no se puede leer."
echo "   Restaurado en preparación: $count usuarios."

echo "Se reemplazará la base de datos '$DB' por: $DUMP ($(du -h "$DUMP" | cut -f1)); la actual quedará como '$PREV'."
if [[ $YES -ne 1 ]]; then
  read -r -p "¿Continuar? escriba RESTAURAR: " answer
  [[ "$answer" == "RESTAURAR" ]] || { echo "Cancelado."; drop_stage; exit 1; }
fi

# While the swap runs (SWAP_WINDOW=1) an interruption must not leave the application stopped or the
# database closed to connections: the signal handler and the failure path share recover_swap.
SWAP_WINDOW=0
db_count() { psql_admin -d postgres -t -A -c "SELECT count(*) FROM pg_database WHERE datname='$1'" 2>/dev/null || echo x; }
# Put the database named $DB back in service: bring the original back if no database has that name,
# then allow connections. Repeats, because a connection may get in; true only if it is really done.
recover_swap() {
  local _
  for _ in 1 2 3 4 5; do
    if [[ "$(db_count "$DB")" == "0" ]]; then
      psql_admin -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='$PREV' AND pid <> pg_backend_pid()" >/dev/null 2>&1 || true
      psql_admin -d postgres -c "ALTER DATABASE \"$PREV\" RENAME TO \"$DB\"" >/dev/null 2>&1 || { sleep 2; continue; }
    fi
    if psql_admin -d postgres -c "ALTER DATABASE \"$DB\" ALLOW_CONNECTIONS true" >/dev/null 2>&1; then
      psql_admin -d postgres -c "ALTER DATABASE \"$PREV\" ALLOW_CONNECTIONS true" >/dev/null 2>&1 || true
      return 0
    fi
    sleep 2
  done
  return 1
}
manual_help() {
  {
    echo "ERROR GRAVE: el intercambio quedó a medias y no se pudo volver atrás. La aplicación está detenida."
    echo "La base original puede estar guardada como '$PREV' y la restaurada como '$STAGE' o '$DB'. Con psql en zt-db:"
    echo "  ALTER DATABASE \"$PREV\" RENAME TO \"$DB\";   ALTER DATABASE \"$DB\" ALLOW_CONNECTIONS true;"
  } >&2
}
on_signal() {
  trap '' INT TERM HUP
  if (( SWAP_WINDOW == 1 )); then
    echo "Interrumpido durante el intercambio: se devuelve el servicio..." >&2
    if recover_swap; then
      compose up -d --wait >/dev/null 2>&1 || echo "Aviso: la aplicación no arrancó; revise 'docker compose ps'." >&2
    else
      manual_help
      exit 5
    fi
  fi
  drop_stage
  exit 130
}
trap on_signal INT TERM HUP

echo "==> Deteniendo la aplicación y cambiando las bases (la actual se conserva como '$PREV')"
SWAP_WINDOW=1
# No connection may exist to either database while they are renamed (workers of TimescaleDB included):
# new ones are refused first, then the open ones are closed.
swap_rc=0
compose stop zt-api zt-worker zt-poller zt-trapd zt-backup >/dev/null \
  && psql_admin -d postgres \
  -c "ALTER DATABASE \"$DB\" ALLOW_CONNECTIONS false" -c "ALTER DATABASE \"$STAGE\" ALLOW_CONNECTIONS false" \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$DB','$STAGE') AND pid <> pg_backend_pid()" >/dev/null \
  && sleep 1 \
  && psql_admin -d postgres -c "ALTER DATABASE \"$DB\" RENAME TO \"$PREV\"" \
       -c "ALTER DATABASE \"$STAGE\" RENAME TO \"$DB\"" || swap_rc=$?
if (( swap_rc != 0 )); then
  # The client may have lost the answer after PostgreSQL did both renames: look before undoing anything.
  if [[ "$(db_count "$PREV")" == "1" && "$(db_count "$STAGE")" == "0" && "$(db_count "$DB")" == "1" ]]; then
    echo "   El intercambio se completó aunque la confirmación se perdió; se continúa." >&2
    swap_rc=0
  fi
fi
if (( swap_rc != 0 )); then
  # put things back; never claim success if it could not be done
  if recover_swap; then
    # the window stays open until the application is running: a signal now restarts it
    if ! compose up -d --wait >/dev/null 2>&1; then
      SWAP_WINDOW=0
      echo "No se pudieron cambiar las bases y la aplicación NO arrancó: la base original está en su sitio; revise 'docker compose ps'." >&2
      exit 6
    fi
    SWAP_WINDOW=0
    drop_stage
    fail_untouched "No se pudieron cambiar las bases; se dejó todo como estaba."
  fi
  manual_help
  exit 5
fi
# the restored database must accept connections: this is checked, not assumed
if ! recover_swap; then manual_help; exit 5; fi
STAGE_CREATED=0  # SWAP_WINDOW stays on until the application is running again (a signal restarts it)

echo "==> Iniciando zt-nms (las migraciones actualizan un respaldo de una versión anterior)"
if ! compose up -d --wait; then
  SWAP_WINDOW=0
  echo "La aplicación no arrancó con la base restaurada. La anterior sigue guardada como '$PREV':" >&2
  echo "  para volver: detenga la aplicación y renombre las bases con ALTER DATABASE (no se hizo nada automático)." >&2
  exit 4
fi
SWAP_WINDOW=0
echo "Listo. La base anterior quedó como '$PREV'; cuando confirme que todo está bien: DROP DATABASE \"$PREV\"."
