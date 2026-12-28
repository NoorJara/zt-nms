#!/usr/bin/env bash
# Real restore test (A1-02, A1-03, A1-05, B-02): zt-restore.sh against a DISPOSABLE PostgreSQL +
# TimescaleDB container, never against the development stack or any installation.
#
#   scripts/test_restore_safety.sh [imagen]     (needs the image already present: no downloads)
#
# Isolation: one compose project `zt-bench-restore-<id>` with its own network, no published ports,
# no volumes (the container filesystem is the data). The only cleanup is `compose down
# --remove-orphans` of THAT project. Synthetic data only. Exit code 0 only if every check passed.
set -uo pipefail

IMAGE="${1:-timescale/timescaledb-ha:pg16.15-ts2.31.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ID="$(date +%H%M%S)-$$"
PROJECT="zt-bench-restore-$ID"
WORK="$(mktemp -d)"
OUT="${RESTORE_TEST_OUT:-$WORK}"
FAILS=0

docker image inspect "$IMAGE" >/dev/null 2>&1 || { echo "falta la imagen $IMAGE (no se descarga nada)" >&2; exit 2; }
mkdir -p "$WORK/opt/packaging" "$WORK/backups"
cp "$ROOT/packaging/zt-restore.sh" "$WORK/opt/packaging/"
printf 'ZTNMS_DB_NAME=ztnms\nZTNMS_DB_USER=postgres\n' > "$WORK/opt/.env"
cat > "$WORK/opt/docker-compose.yml" <<EOF
name: $PROJECT
services:
  zt-db:
    image: $IMAGE
    entrypoint: ["docker-entrypoint.sh"]
    command: ["postgres"]
    environment: { POSTGRES_PASSWORD: synthetic-only, POSTGRES_HOST_AUTH_METHOD: trust }
    healthcheck: { test: ["CMD-SHELL", "pg_isready -U postgres -d postgres"], interval: 2s, retries: 60 }
  zt-api: { image: $IMAGE, entrypoint: ["sleep","infinity"], depends_on: [zt-db] }
  zt-worker: { image: $IMAGE, entrypoint: ["sleep","infinity"] }
  zt-poller: { image: $IMAGE, entrypoint: ["sleep","infinity"] }
  zt-trapd: { image: $IMAGE, entrypoint: ["sleep","infinity"] }
  zt-backup: { image: $IMAGE, entrypoint: ["sleep","infinity"] }
EOF

# zt-restore.sh reads the compose project from ZTNMS_PROJECT (default `zt-nms` = the DEVELOPMENT stack):
# it MUST point at this disposable project, and the test refuses to go on otherwise.
export ZTNMS_PROJECT="$PROJECT"
case "$ZTNMS_PROJECT" in zt-bench-restore-*) ;; *) echo "proyecto no desechable: $ZTNMS_PROJECT" >&2; exit 2 ;; esac

cleanup() { (cd "$WORK/opt" && docker compose -p "$PROJECT" down --remove-orphans >/dev/null 2>&1); }
trap cleanup EXIT
C() { (cd "$WORK/opt" && docker compose -p "$PROJECT" "$@"); }
SQL() { C exec -T zt-db psql -X -q -t -A -v ON_ERROR_STOP=1 -U postgres -d "${DBN:-ztnms}" -c "$1"; }
PG() { C exec -T zt-db psql -X -q -t -A -U postgres -d postgres -c "$1"; }
ok() { echo "  PASS  $1"; }
bad() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
check() { if [ "$2" = "$3" ]; then ok "$1 ($3)"; else bad "$1: se esperaba '$3' y hay '$2'"; fi; }
running() { C ps --status running --format '{{.Service}}' | sort | tr '\n' ' '; }

echo "== Preparación (proyecto $PROJECT, nada publicado, sin volúmenes)"
C up -d --wait >/dev/null || { echo "no arrancó el entorno desechable" >&2; exit 2; }
PG "CREATE DATABASE ztnms" >/dev/null
SQL "CREATE EXTENSION IF NOT EXISTS timescaledb" >/dev/null 2>&1
SQL "CREATE TABLE app_user(id serial primary key, name text); INSERT INTO app_user(name) SELECT 'u'||g FROM generate_series(1,50) g;
     CREATE TABLE user_session(id serial primary key, uid int); INSERT INTO user_session(uid) SELECT g FROM generate_series(1,5) g;
     CREATE TABLE backup_run(id serial primary key, status text, filename text, size_bytes bigint, finished_at timestamptz, error text);
     INSERT INTO backup_run(status) VALUES ('running');
     CREATE TABLE sample(time timestamptz not null, item_id int, value double precision);
     SELECT create_hypertable('sample','time',chunk_time_interval=>interval '1 day');
     INSERT INTO sample SELECT now() - (g||' hours')::interval, g%7, g FROM generate_series(1,4000) g;" >/dev/null
check "origen: filas de la serie" "$(SQL 'SELECT count(*) FROM sample')" "4000"
GOOD="zt-backup-20261226-120000-1-manual.dump"
C exec -T zt-db pg_dump -U postgres -Fc ztnms > "$WORK/backups/$GOOD"
SQL "INSERT INTO app_user(name) VALUES ('witness-after-backup')" >/dev/null   # exists only in the CURRENT database
printf '' > "$WORK/backups/empty.dump"
head -c 4000 /dev/urandom > "$WORK/backups/garbage.dump"
head -c $(( $(stat -c %s "$WORK/backups/$GOOD") / 2 )) "$WORK/backups/$GOOD" > "$WORK/backups/half.dump"
head -c 3000 "$WORK/backups/$GOOD" > "$WORK/backups/head.dump"
BEFORE="$(running)"

state_intact() {
  check "$1: la base actual conserva su testigo" "$(SQL "SELECT count(*) FROM app_user WHERE name='witness-after-backup'")" "1"
  check "$1: las sesiones siguen" "$(SQL 'SELECT count(*) FROM user_session')" "5"
  check "$1: la aplicación sigue en marcha" "$(running)" "$BEFORE"
  check "$1: no queda base de preparación" "$(PG "SELECT count(*) FROM pg_database WHERE datname LIKE 'ztnms\_rn\_%'")" "0"
}

echo "== Respaldos inservibles: no se toca nada"
for f in empty garbage half head; do
  (cd "$WORK/opt" && bash packaging/zt-restore.sh --yes "$WORK/backups/$f.dump") > "$OUT/restore-$f.log" 2>&1
  rc=$?
  [ "$rc" -ne 0 ] && ok "$f: rechazado (código $rc)" || bad "$f: no fue rechazado"
  state_intact "$f"
done

echo "== Una base preexistente con nombre parecido no se toca (B-02 of the review)"
PG "CREATE DATABASE ztnms_rn_keepme" >/dev/null
echo "== Restauración válida con ruta relativa desde otro directorio (A1-03)"
(cd "$WORK/backups" && bash "$WORK/opt/packaging/zt-restore.sh" --yes "$GOOD") > "$OUT/restore-relative.log" 2>&1
check "ruta relativa: terminó bien" "$?" "0"
check "la base ajena sigue ahí" "$(PG "SELECT count(*) FROM pg_database WHERE datname='ztnms_rn_keepme'")" "1"

echo "== Resultado de la restauración válida"
check "testigo posterior al respaldo ya no está" "$(SQL "SELECT count(*) FROM app_user WHERE name='witness-after-backup'")" "0"
check "usuarios del respaldo" "$(SQL 'SELECT count(*) FROM app_user')" "50"
check "serie restaurada (hypertable)" "$(SQL 'SELECT count(*) FROM sample')" "4000"
check "chunks de TimescaleDB presentes" "$(SQL "SELECT count(*) > 0 FROM timescaledb_information.chunks WHERE hypertable_name='sample'")" "t"
check "todas las sesiones cerradas (A1-05)" "$(SQL 'SELECT count(*) FROM user_session')" "0"
check "el respaldo quedó registrado como ok" "$(SQL "SELECT status FROM backup_run ORDER BY id LIMIT 1")" "ok"
PREV="$(PG "SELECT datname FROM pg_database WHERE datname LIKE 'ztnms\_prev\_%'")"
check "la base anterior se conserva" "$(printf '%s' "$PREV" | grep -c .)" "1"
check "la anterior aún tiene el testigo" "$(DBN="$PREV" SQL "SELECT count(*) FROM app_user WHERE name='witness-after-backup'")" "1"
check "la aplicación arrancó de nuevo" "$(running)" "$BEFORE"

echo "== Intercambio interrumpido con SIGKILL entre los dos renombrados: la siguiente corrida lo repara (review round 12)"
SQL "INSERT INTO app_user(name) VALUES ('witness-killed')" >/dev/null
PG "ALTER DATABASE ztnms RENAME TO ztnms_prev_29990101000000" >/dev/null   # the state a killed swap leaves
PG "CREATE DATABASE \"ztnmsXprev_29991231000000\"" >/dev/null   # a look-alike that a SQL pattern would pick (review round 13)
check "estado simulado: no hay base con el nombre de la aplicación" "$(PG "SELECT count(*) FROM pg_database WHERE datname='ztnms'")" "0"
(cd "$WORK/opt" && bash packaging/zt-restore.sh --yes "$WORK/backups/$GOOD") > "$OUT/restore-healed.log" 2>&1
check "reparado y restaurado: terminó bien" "$?" "0"
check "la base parecida no se tocó" "$(PG "SELECT count(*) FROM pg_database WHERE datname='ztnmsXprev_29991231000000'")" "1"
PG "DROP DATABASE \"ztnmsXprev_29991231000000\"" >/dev/null
check "la base de la aplicación existe y es la restaurada" "$(SQL "SELECT count(*) FROM app_user WHERE name='witness-killed'")" "0"
HEALED_PREV="$(PG "SELECT datname FROM pg_database WHERE datname LIKE 'ztnms\_prev\_%' ORDER BY datname")"
FOUND=0
for d in $HEALED_PREV; do [ "$(DBN="$d" SQL "SELECT count(*) FROM app_user WHERE name='witness-killed'" 2>/dev/null)" = "1" ] && FOUND=1; done
check "la original reparada (con su testigo) se conserva como copia anterior" "$FOUND" "1"
check "la aplicación arrancó" "$(running)" "$BEFORE"

echo "== Archivo renombrado durante la confirmación (B-02 de external review)"
cp "$WORK/backups/$GOOD" "$WORK/backups/moving.dump"
SQL "INSERT INTO app_user(name) VALUES ('witness-2')" >/dev/null
( cd "$WORK/opt" || exit 2
  ( sleep 8; mv "$WORK/backups/moving.dump" "$WORK/backups/moved.dump" ) &
  { sleep 14; printf 'RESTAURAR\n'; } | bash "$WORK/opt/packaging/zt-restore.sh" "$WORK/backups/moving.dump"
  wait ) > "$OUT/restore-moved.log" 2>&1
check "renombrado a mitad: se restauró el mismo archivo" "$(SQL "SELECT count(*) FROM app_user WHERE name='witness-2'")" "0"

echo
if [ "$FAILS" -eq 0 ]; then echo "RESULTADO: todo correcto (registros en $OUT)"; else echo "RESULTADO: $FAILS comprobaciones fallaron (registros en $OUT)"; fi
exit $(( FAILS > 0 ))
