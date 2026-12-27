#!/usr/bin/env bash
# zt-nms installer / updater. Run from the extracted bundle or registry-installer directory:
#
#   sudo ./install.sh                         # interactive install or update in /opt/zt-nms
#   sudo ./install.sh --non-interactive       # no prompts; a one-time admin password is printed
#   ./install.sh --dir /srv/zt-nms --web-port 8480 --admin-user admin
#   sudo ./install.sh --web-bind 10.20.0.5    # fresh install: web only on the management interface
#   sudo ./install.sh --https-proxy           # fresh install: web behind an HTTPS reverse proxy
#                                             # (127.0.0.1, or --web-bind IP) with a Secure session cookie
#   sudo ./install.sh --preflight [--format json]   # update only: report which CLI access and traps it
#                                             # would stop honouring; changes nothing (exit 0/20/40/50)
#   sudo ./install.sh --ack-impact REPORT_ID  # update: proceed accepting exactly that report
#   sudo ./install.sh --recheck               # after an update: compare what works now with the report
#
# Fresh install: checks requirements, generates .env (random DB password and ZTNMS_SECRET_KEY),
# loads images, starts the stack and creates the first admin (must change the password).
# Update: keeps .env and the data volume, adds new .env keys, backs up the database (pg_dump)
# before migrating, loads the new images and restarts. The offline bundle downloads nothing; the
# installer carried by a published image (INSTALL.md, «Desde el registro») pulls them.
set -euo pipefail

BUNDLE="$(cd "$(dirname "$0")" && pwd)"
TARGET="/opt/zt-nms"
INTERACTIVE=1
ADMIN_USER="admin"
WEB_PORT=""
WEB_BIND=""
HTTPS_PROXY=0
PREFLIGHT_ONLY=0
RECHECK=0
ACK_IMPACT=""
FORMAT="text"
PROJECT="${ZTNMS_PROJECT:-zt-nms}"
# Defaults of ZTNMS_MODULES shipped by earlier versions (extglob case pattern). Extend it on every
# release: 0.1.0 = about, 0.2.0 = about,snmp,discovery, 0.3.0/0.4.0 = about,snmp,discovery,mibdb,
# 0.5.0/0.6.0 = about,snmp,discovery,mibdb,cli,topology,validators, 0.7.0 = ...,poller,
# 0.8.0/0.9.0 = ...,poller,alerting, 0.10.0-0.12.0 = ...,topology,selfhealth,validators,poller,alerting,
# 0.13.0-0.14.0 = ...,selfhealth,datasources,validators,poller,alerting (adds ai from 0.14.0 on).
shopt -s extglob
PREVIOUS_DEFAULT_MODULES_PATTERN="@(about|about,snmp,discovery|about,snmp,discovery,mibdb|about,snmp,discovery,mibdb,cli,topology,validators|about,snmp,discovery,mibdb,cli,topology,validators,poller|about,snmp,discovery,mibdb,cli,topology,validators,poller,alerting|about,snmp,discovery,mibdb,cli,topology,selfhealth,validators,poller,alerting|about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting)"

usage() { sed -n '2,19p' "$0"; exit "${1:-0}"; }
say() { if [[ "${FORMAT:-text}" == json ]]; then printf '\n==> %s\n' "$*" >&2; else printf '\n==> %s\n' "$*"; fi; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) TARGET="$2"; shift 2 ;;
    --non-interactive) INTERACTIVE=0; shift ;;
    --admin-user) ADMIN_USER="$2"; shift 2 ;;
    --web-port) WEB_PORT="$2"; shift 2 ;;
    --web-bind) WEB_BIND="$2"; shift 2 ;;
    --https-proxy) HTTPS_PROXY=1; shift ;;
    --preflight) PREFLIGHT_ONLY=1; shift ;;
    --recheck) RECHECK=1; shift ;;
    --ack-impact) ACK_IMPACT="${2:-}"; [[ "$ACK_IMPACT" =~ ^[0-9a-f]{16}$ ]] || die "--ack-impact espera el identificador del informe (16 hexadecimales)."; shift 2 ;;
    --format) FORMAT="${2:-}"; [[ "$FORMAT" == text || "$FORMAT" == json ]] || die "--format admite text o json."; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "unknown option: $1" >&2; usage 2 ;;
  esac
done
[[ -t 0 ]] || INTERACTIVE=0
[[ "$PROJECT" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "ZTNMS_PROJECT inválido."

VERSION="$(cat "$BUNDLE/VERSION")"
DB_IMAGE="$(cat "$BUNDLE/images/DB_IMAGE")"
# A registry installer names the image to download; the offline bundle carries the images.
APP_IMAGE="$(cat "$BUNDLE/images/APP_IMAGE" 2>/dev/null || echo "zt-nms:$VERSION")"
compose() { docker compose -p "$PROJECT" --project-directory "$TARGET" -f "$TARGET/docker-compose.yml" "$@"; }
env_get() { sed -n "s/^$1=\([^#]*\).*/\1/p" "$TARGET/.env" | tail -1 | tr -d ' "'"'"; }
env_get_raw() { # the value exactly as written (only one pair of surrounding quotes and a trailing « #comment» go)
  local v
  v="$(sed -n "s/^$1=//p" "$TARGET/.env" | tail -1)"
  case "$v" in
    \"*\") v="${v#\"}"; v="${v%\"}" ;;
    \'*\') v="${v#\'}"; v="${v%\'}" ;;
    *) v="${v%% #*}" ;;
  esac
  printf '%s' "$v"
}
random_string() { tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1" || true; }

# env_put FILE KEY VALUE: set KEY=VALUE in FILE (appended if absent). The value goes to awk through
# the environment, never through its argument list, so no other user can read a password or the
# master key with `ps` while the installer runs (A1-04). Mode and content of the rest are kept.
env_put() {
  local file="$1" tmp
  tmp="$(mktemp "$file.XXXXXX")" || return 1
  EP_KEY="$2" EP_VAL="$3" awk 'BEGIN { k = ENVIRON["EP_KEY"] "="; v = ENVIRON["EP_VAL"]; seen = 0 }
    index($0, k) == 1 { if (!seen) print k v; seen = 1; next }
    { print }
    END { if (!seen) print k v }' "$file" > "$tmp" || { rm -f "$tmp"; return 1; }
  chmod --reference="$file" "$tmp" 2>/dev/null || chmod 600 "$tmp"
  mv "$tmp" "$file"
}

# BEGIN web-access
# Fresh installs only: where the web listens and whether the session cookie is Secure. An existing
# installation keeps whatever its .env says (this is never called on an update).
web_access_env() { # $1 = the new .env file; reads WEB_BIND and HTTPS_PROXY
  local bind="$WEB_BIND"
  [[ $HTTPS_PROXY -eq 1 && -z "$bind" ]] && bind="127.0.0.1"
  if [[ -n "$bind" ]]; then
    [[ "$bind" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "--web-bind espera una IPv4 (la de la interfaz de gestión)."
    sed -i "s|^ZTNMS_WEB_BIND=.*|ZTNMS_WEB_BIND=$bind|" "$1"
  fi
  if [[ $HTTPS_PROXY -eq 1 ]]; then
    sed -i "s|^ZTNMS_WEB_HTTPS=[a-z]*|ZTNMS_WEB_HTTPS=true|" "$1"
  fi
}
# END web-access

# --- 1. requirements ---------------------------------------------------------------------------
say "zt-nms $VERSION — comprobando requisitos"
# The published image is built for x86_64 (amd64) only: on another architecture the containers would not start.
case "$(uname -m)" in
  x86_64|amd64) ;;
  *) die "Arquitectura no soportada: $(uname -m). zt-nms se publica solo para x86_64 (amd64) (ver INSTALL.md, 'Requisitos')." ;;
esac
command -v docker >/dev/null || die "Docker no está instalado (ver INSTALL.md, 'Requisitos')."
docker info >/dev/null 2>&1 || die "No se puede usar Docker (¿servicio detenido o falta sudo / grupo docker?)."
docker compose version >/dev/null 2>&1 || die "Falta el plugin 'docker compose' v2."
(cd "$BUNDLE" && sha256sum --quiet -c SHA256SUMS) || die "El bundle está dañado (SHA256SUMS no coincide)."

UPDATE=0
OLD_VERSION=""
# An installation that lost files is neither a fresh install nor an update: treating it as one would
# generate NEW secrets for a database that already exists (it could no longer decrypt what it stores).
# The documented restore on a new server is a .env copied to an empty server: no VERSION, no data volume.
prior_traces=""
[[ -f "$TARGET/VERSION" ]] && prior_traces="$prior_traces VERSION"
[[ -f "$TARGET/docker-compose.yml" ]] && prior_traces="$prior_traces docker-compose.yml"
docker volume inspect "${PROJECT}_pgdata" >/dev/null 2>&1 && prior_traces="$prior_traces volumen-${PROJECT}_pgdata"
if [[ ! -f "$TARGET/.env" && -n "$prior_traces" ]] \
   || [[ -f "$TARGET/.env" && ! -f "$TARGET/docker-compose.yml" && -n "$prior_traces" ]]; then
  {
    echo "La instalación en $TARGET está incompleta (rastros de una instalación previa:$prior_traces)."
    if [[ -f "$TARGET/.env" ]]; then echo "Falta docker-compose.yml."; else echo "Falta .env."; fi
    echo "No se modificó nada ni se generaron secretos nuevos: con otros secretos la base existente no se podría descifrar."
    echo "Recupere el archivo desde el respaldo de la instalación (o restaure en un servidor vacío, ver INSTALL.md, sección 6) y repita."
  } >&2
  exit 40
fi
if [[ -f "$TARGET/.env" ]]; then
  UPDATE=1
  OLD_VERSION="$(cat "$TARGET/VERSION" 2>/dev/null || echo desconocida)"
  say "Instalación existente en $TARGET (versión $OLD_VERSION): se actualizará a $VERSION"
else
  say "Instalación nueva en $TARGET"
fi

port_in_use() {
  local port="$1"
  if command -v ss >/dev/null; then ss -ltnH "sport = :$port" 2>/dev/null | grep -q .; else return 1; fi
}

# Download before writing anything: a failed download leaves no half installation behind.
if [[ -f "$BUNDLE/images/APP_IMAGE" ]]; then
  say "Descargando imágenes del registro"
  docker pull "$APP_IMAGE" || die "No se pudo descargar $APP_IMAGE (revise la conexión; si la imagen es privada, 'sudo docker login ghcr.io')."
  docker image inspect "$DB_IMAGE" >/dev/null 2>&1 || docker pull "$DB_IMAGE" \
    || die "No se pudo descargar la imagen de la base ($DB_IMAGE)."
  # these files and the image must come from the same build
  docker run --rm --network none --entrypoint cat "$APP_IMAGE" /opt/ztnms/kit.tar \
    | tar -xO "zt-nms-$VERSION/SHA256SUMS" | cmp -s - "$BUNDLE/SHA256SUMS" \
    || die "El instalador no corresponde a la imagen descargada: extráigalo de nuevo desde $APP_IMAGE."
fi

# --- 1b. pre-update check ----------------------------------------------------------------------
# Only an UPDATE of an existing installation is checked (a fresh install and a restore on a new
# server have nothing to lose). It runs BEFORE anything of the installation is modified: .env,
# images of the stack and the database stay as they are. It reads the previous database in a
# read-only transaction from the new image (no migration, no application start).
# Exit codes: 0 compatible · 20 loss or concrete risk · 40 incomplete · 50 applied with confirmed loss.
PF_DIR="$TARGET/preflight"
pf_ready() {
  [[ -f "$TARGET/.env" && -f "$TARGET/docker-compose.yml" ]]
}
load_offline_images() {
  [[ -f "$BUNDLE/images/APP_IMAGE" ]] && return 0
  [[ "${IMAGES_LOADED:-0}" == 1 ]] && return 0
  say "Cargando imágenes (sin internet)"
  # stdout stays clean: --format json must be parseable
  gunzip -c "$BUNDLE/images/zt-db.tar.gz" | docker load >&2
  gunzip -c "$BUNDLE/images/zt-nms.tar.gz" | docker load >&2
  IMAGES_LOADED=1
}
pf_docker() { # the new image, on the network of the previous stack, with the PF_DIR mounted
  local owner="10001"
  [[ "$(id -u)" -eq 0 ]] && { mkdir -p "$PF_DIR"; chown "$owner:$owner" "$PF_DIR"; chmod 0700 "$PF_DIR"; } \
    || { mkdir -p "$PF_DIR"; owner="$(stat -c %u "$PF_DIR")"; }
  local net
  net="$(docker inspect "$(compose ps -q zt-db 2>/dev/null | head -1)" --format '{{range $k, $_ := .NetworkSettings.Networks}}{{$k}} {{end}}' 2>/dev/null | awk '{print $1}')"
  if [[ -z "$net" ]]; then
    echo "La base de la instalación anterior (zt-db) no está en marcha: no se puede leer. No se cambió nada." >&2
    echo "Inícielas con: cd $TARGET && docker compose -p $PROJECT up -d zt-db   y repita el chequeo." >&2
    return 40
  fi
  # the password travels in the environment of the docker client (never in its arguments, which any
  # local user can read with ps) and the value is taken exactly as written in .env
  ZTNMS_DB_PASSWORD="$(env_get_raw ZTNMS_DB_PASSWORD)" \
  docker run --rm --network "$net" -u "$owner:$owner" \
    -e ZTNMS_DB_HOST=zt-db -e ZTNMS_DB_PORT=5432 \
    -e "ZTNMS_DB_USER=$(env_get_raw ZTNMS_DB_USER)" -e ZTNMS_DB_PASSWORD \
    -e "ZTNMS_DB_NAME=$(env_get_raw ZTNMS_DB_NAME)" \
    -v "$PF_DIR:/preflight" --entrypoint ztnms "$APP_IMAGE" preflight "$@"
}
pf_latest_id() { sed -n 's/.*"report_id": *"\([0-9a-f]\{16\}\)".*/\1/p' "$PF_DIR/latest.json" 2>/dev/null | head -1 || true; }
pf_accept_latest() { # a compatible check must leave a readable report AND a usable «before»: nothing could be compared afterwards
  PF_ACCEPTED_ID="$(pf_latest_id)" || PF_ACCEPTED_ID=""
  if [[ -z "$PF_ACCEPTED_ID" ]]; then
    echo "El chequeo previo terminó bien pero no dejó un informe legible: no se modificó nada (no habría con qué comparar el resultado)." >&2
    exit 40
  fi
  pf_require_reference "$PF_ACCEPTED_ID"
}
pf_require_reference() { # the CLI decides whether before-<id>.json is usable (exists, same id, intact, this schema)
  local rc=0
  pf_docker --check-reference "$1" --dir /preflight || rc=$?
  [[ $rc -eq 0 ]] || { echo "No se modificó nada: sin una referencia utilizable no se podría comparar el resultado." >&2; exit 40; }
}
pf_json_field() { sed -n "s/.*\"$2\": *\"\([^\"]*\)\".*/\1/p" "$1" 2>/dev/null | head -1 || true; }
pf_db_revisions() { # the schema revisions of the database that is running now, e.g. «0052,about_0001»
  compose exec -T zt-db psql -U "$(env_get_raw ZTNMS_DB_USER)" -d "$(env_get_raw ZTNMS_DB_NAME)" -Atc \
    "select version_num from alembic_version order by 1" 2>/dev/null | paste -sd, - || true
}
pf_load_marker() { # reads inprogress.json: sets PF_MARK_ID and PF_MARK_STARTED (did the migration start?)
  PF_MARK_ID=""; PF_MARK_STARTED=0
  local f="$PF_DIR/inprogress.json" id from to kind revs ack cur
  [[ -f "$f" ]] || return 0
  id="$(pf_json_field "$f" report_id)"; from="$(pf_json_field "$f" from_version)"
  to="$(pf_json_field "$f" to_version)"; kind="$(pf_json_field "$f" kind)"; revs="$(pf_json_field "$f" revisions)"
  if [[ ! "$id" =~ ^[0-9a-f]{16}$ || -z "$from" || -z "$to" || -z "$revs" || ! -s "$PF_DIR/before-$id.json" ]]; then
    echo "Hay una actualización interrumpida cuyo registro ($f) está incompleto: no se continúa a ciegas." >&2
    echo "No se modificó nada. Restaure el respaldo de $TARGET/backups o revise el registro y bórrelo solo si está seguro." >&2
    exit 40
  fi
  if [[ "$OLD_VERSION" == "$VERSION" && "$to" == "$VERSION" ]]; then
    rm -f "$f"  # VERSION was written: the update finished and only the marker was left behind
    return 0
  fi
  if [[ "$from" != "$OLD_VERSION" || "$to" != "$VERSION" ]]; then
    echo "Hay una actualización interrumpida de $from a $to; este instalador es el $VERSION y la instalación es la $OLD_VERSION." >&2
    echo "No se modificó nada. Use el instalador de la versión $to para terminarla, o restaure el respaldo de $TARGET/backups." >&2
    exit 40
  fi
  if [[ "$kind" == ack ]]; then
    ack="$PF_DIR/ack-$id.json"
    [[ -s "$ack" && "$(pf_json_field "$ack" report_id)" == "$id" ]] || {
      echo "La aceptación del informe $id falta o está dañada: no se continúa. No se modificó nada." >&2
      exit 40
    }
  fi
  cur="$(pf_db_revisions)"
  if [[ -z "$cur" ]]; then
    # a cut during «compose up» can leave the database container stopped: starting ONLY zt-db migrates nothing
    compose up -d --wait zt-db >/dev/null 2>&1 || true
    cur="$(pf_db_revisions)"
  fi
  if [[ -z "$cur" ]]; then
    echo "No se pudo leer la revisión de la base para saber si la migración ya empezó (¿zt-db detenida?). No se modificó nada." >&2
    echo "Inicie la base: cd $TARGET && docker compose -p $PROJECT up -d zt-db   y repita." >&2
    exit 40
  fi
  PF_MARK_ID="$id"
  [[ "$cur" != "$revs" ]] && PF_MARK_STARTED=1
  return 0
}
pf_post() { # compare what works now with the report that foresaw it; never reverts anything
  local ref="$1" rc=0
  pf_docker --post "/preflight/$(basename "$ref")" --format "$FORMAT" --dir /preflight ${2:+"$2"} || rc=$?
  return $rc
}
pf_applied_check() { # the version in $TARGET is already this one: say what was installed and what needs attention
  local id ref
  id=""
  [[ "$(pf_json_field "$PF_DIR/applied.json" to_version)" == "$VERSION" ]] && id="$(pf_json_field "$PF_DIR/applied.json" report_id)"
  [[ -n "$id" ]] || id="$(pf_latest_id)"; ref="$PF_DIR/before-$id.json"
  if [[ -z "$id" || ! -f "$ref" ]]; then
    echo "No hay un informe previo guardado: no se puede comparar con lo que había antes de actualizar." >&2
    return 40
  fi
  say "zt-nms $VERSION ya está instalado: se compara con el informe previo $id"
  local rc=0
  pf_post "$ref" || rc=$?
  [[ $rc -eq 0 || $rc -eq 50 ]] || rc=40  # any other failure is «could not evaluate», not a verdict
  [[ $rc -eq 50 ]] && echo "ATENCIÓN: la actualización ya está aplicada y hay pérdida confirmada. No se reinstala ni se revierte la base: corrija con las indicaciones de arriba." >&2
  return $rc
}
PF_FINISHED=0
pf_on_exit() { # a failure after the comparison (admin creation, summary) must not hide a 40/50
  local rc=$?
  [[ $PF_FINISHED -eq 1 || "${PF_EXIT:-0}" -eq 0 ]] && exit "$rc"
  PF_FINISHED=1
  [[ $rc -ne 0 ]] && echo "   (además, una etapa posterior falló con código $rc)" >&2
  pf_finish
  exit "$rc"
}
pf_finish() { # the update IS applied: the exit code says what the comparison found
  PF_FINISHED=1
  if [[ "${PF_EXIT:-0}" -eq 50 ]]; then
    echo "   ATENCIÓN: hay pérdida de cobertura confirmada (ver arriba). Los servicios están sanos; el acceso o las notificaciones indicados requieren su atención." >&2
    echo "   Re-evaluar sin reinstalar: sudo ./install.sh --recheck" >&2
    exit 50
  fi
  if [[ "${PF_EXIT:-0}" -ne 0 ]]; then
    # 40 (or any other failure): applied, but nobody checked what it did to the accesses
    echo "   ATENCIÓN: la actualización se aplicó, pero la comparación posterior no pudo completarse (código $PF_EXIT): no hay evaluación válida de la cobertura." >&2
    echo "   Re-evaluar sin reinstalar: sudo ./install.sh --recheck" >&2
    exit 40
  fi
}
pf_after() { # sets PF_EXIT: 0 compatible, 50 loss, 40 the comparison could not be made
  PF_EXIT=0
  [[ $UPDATE -eq 1 && -n "${PF_ACCEPTED_ID:-}" ]] || return 0
  if [[ -f "$PF_DIR/before-$PF_ACCEPTED_ID.json" ]]; then
    say "Comparando lo previsto con el resultado (cobertura de monitoreo, aparte de la salud de los servicios)"
    pf_post "$PF_DIR/before-$PF_ACCEPTED_ID.json" --accepted || PF_EXIT=$?
  else
    echo "   No se encuentra el informe previo $PF_ACCEPTED_ID: no se puede comparar lo previsto con el resultado." >&2
    PF_EXIT=40
  fi
}
if [[ $UPDATE -eq 1 ]] && pf_ready; then
  if [[ "$OLD_VERSION" == "$VERSION" && ( $RECHECK -eq 1 || $PREFLIGHT_ONLY -eq 1 ) ]]; then
    load_offline_images
    rc=0; pf_applied_check || rc=$?
    exit "$rc"
  fi
  [[ $RECHECK -eq 1 ]] && die "--recheck compara tras actualizar: esta instalación es la $OLD_VERSION y el instalador es el $VERSION."
  load_offline_images
  PF_MARK_ID=""; PF_MARK_STARTED=0
  [[ $PREFLIGHT_ONLY -eq 0 && -z "$ACK_IMPACT" ]] && pf_load_marker
  if [[ -n "$PF_MARK_ID" && $PF_MARK_STARTED -eq 1 ]]; then
    # the migration already started: re-reading the base would take the NEW state as «before»
    say "Se retoma la actualización interrumpida del informe aceptado $PF_MARK_ID (la migración ya había empezado: no se vuelve a leer la base)"
    pf_require_reference "$PF_MARK_ID"
    PF_ACCEPTED_ID="$PF_MARK_ID"; PF_RESUMED=1
  elif [[ -n "$PF_MARK_ID" ]]; then
    # cut BEFORE migrating: what was accepted may no longer describe the installation. It is checked again below
    # (--verify-current) and the update stops with 21 if the accesses changed.
    say "Actualización interrumpida antes de migrar (informe $PF_MARK_ID): se vuelve a comprobar que lo aceptado sigue siendo válido"
    pf_require_reference "$PF_MARK_ID"
    PF_ACCEPTED_ID="$PF_MARK_ID"
  else
  say "Chequeo previo a actualizar (no se modifica nada)"
  if [[ -n "$ACK_IMPACT" && $PREFLIGHT_ONLY -eq 0 ]]; then
    rc=0
    pf_docker --ack "$ACK_IMPACT" --by "${SUDO_USER:-$(id -un)}" --old-version "$OLD_VERSION" --dir /preflight || rc=$?
    [[ $rc -eq 0 ]] || { echo "No se aceptó el impacto (código $rc): no se modificó nada." >&2; exit "$rc"; }
    PF_ACCEPTED_ID="$ACK_IMPACT"
  else
    rc=0
    pf_docker --format "$FORMAT" --old-version "$OLD_VERSION" --dir /preflight || rc=$?
    if [[ $PREFLIGHT_ONLY -eq 1 ]]; then exit "$rc"; fi
    case "$rc" in
      0) pf_accept_latest ;;
      20) echo "" >&2
          echo "La actualización se detuvo antes de modificar nada. Para continuar aceptando exactamente este informe:" >&2
          echo "   sudo ./install.sh --ack-impact $(pf_latest_id)" >&2
          echo "Aceptar el impacto no otorga ningún acceso: solo registra que el administrador fue informado." >&2
          exit 20 ;;
      *) echo "Chequeo previo no concluyente (código $rc): no se modificó nada." >&2; exit "$rc" ;;
    esac
  fi
  fi
elif [[ $PREFLIGHT_ONLY -eq 1 || $RECHECK -eq 1 ]]; then
  say "No hay una instalación existente que revisar: nada que evaluar"
  exit 0
fi

# --- 2. configuration --------------------------------------------------------------------------
mkdir -p "$TARGET/backups" "$TARGET/packaging" "$TARGET/mibs-import"
# zt-backup runs as uid 1000 (postgres in the database image) and writes here.
if [[ "$(id -u)" -eq 0 ]]; then
  chown 1000:1000 "$TARGET/backups" && chmod 0750 "$TARGET/backups"
elif [[ "$(stat -c %u "$TARGET/backups")" != 1000 ]]; then
  echo "   AVISO: $TARGET/backups debe ser escribible por uid 1000 (ejecute como root o: sudo chown 1000:1000 $TARGET/backups)"
fi
if [[ $UPDATE -eq 0 ]]; then
  [[ -n "$WEB_PORT" ]] || WEB_PORT=8480
  port_in_use "$WEB_PORT" && die "El puerto $WEB_PORT ya está en uso. Use --web-port."
  db_port="${ZTNMS_DB_HOST_PORT:-127.0.0.1:5433}"
  db_port="${db_port##*:}"
  port_in_use "$db_port" && die "El puerto $db_port (PostgreSQL de zt-nms) ya está en uso."
  umask 077
  sed -e "s|^ZTNMS_WEB_PORT=.*|ZTNMS_WEB_PORT=$WEB_PORT|" \
      -e "s|^ZTNMS_ENV=.*|ZTNMS_ENV=prod|" \
      "$BUNDLE/.env.example" > "$TARGET/.env"
  env_put "$TARGET/.env" ZTNMS_DB_PASSWORD "$(random_string 32)"
  web_access_env "$TARGET/.env"
  umask 022
else
  # Add keys introduced by this version, never overwrite existing values.
  added=0
  while IFS= read -r line; do
    key="${line%%=*}"
    [[ "$line" =~ ^ZTNMS_[A-Z0-9_]+= ]] || continue
    grep -q "^$key=" "$TARGET/.env" && continue
    [[ $added -eq 0 ]] && printf '\n# --- agregado al actualizar a %s ---\n' "$VERSION" >> "$TARGET/.env"
    echo "$line" >> "$TARGET/.env"
    added=$((added + 1))
  done < "$BUNDLE/.env.example"
  [[ $added -gt 0 ]] && echo "   $added variable(s) nuevas agregadas a $TARGET/.env"

  # Document size limit: 50 MB (default until 0.2.0) is too small for vendor manuals (~100 MB PDFs).
  if [[ "$(env_get ZTNMS_DOCS_MAX_MB)" == "50" ]]; then
    sed -i "s|^ZTNMS_DOCS_MAX_MB=.*|ZTNMS_DOCS_MAX_MB=200|" "$TARGET/.env"
    echo "   ZTNMS_DOCS_MAX_MB: 50 -> 200 (nuevo valor por defecto de $VERSION)"
  fi

  # Active modules: if the value is exactly a default shipped by an earlier version (never edited),
  # move it to this version's default so new modules are enabled. A customised value is kept.
  new_modules="$(sed -n 's/^ZTNMS_MODULES=\([^#]*\).*/\1/p' "$BUNDLE/.env.example" | tr -d ' ')"
  cur_modules="$(env_get ZTNMS_MODULES)"
  case "$cur_modules" in
    $PREVIOUS_DEFAULT_MODULES_PATTERN)
      if [[ -n "$new_modules" && "$cur_modules" != "$new_modules" ]]; then
        sed -i "s|^ZTNMS_MODULES=.*|ZTNMS_MODULES=$new_modules|" "$TARGET/.env"
        echo "   Módulos activos actualizados al valor por defecto de $VERSION: $new_modules"
      fi ;;
    *)
      if [[ "$cur_modules" != "$new_modules" ]]; then
        echo "   ZTNMS_MODULES personalizado ($cur_modules); se conserva. Disponibles en $VERSION: $new_modules"
      fi ;;
  esac
fi
# The services use a database role without superuser: give it a name and a random password.
if [[ -z "$(env_get ZTNMS_DB_APP_PASSWORD)" ]]; then
  grep -q '^ZTNMS_DB_APP_USER=' "$TARGET/.env" || echo "ZTNMS_DB_APP_USER=" >> "$TARGET/.env"
  grep -q '^ZTNMS_DB_APP_PASSWORD=' "$TARGET/.env" || echo "ZTNMS_DB_APP_PASSWORD=" >> "$TARGET/.env"
  sed -i "s|^ZTNMS_DB_APP_USER=.*|ZTNMS_DB_APP_USER=ztnms_app|" "$TARGET/.env"
  env_put "$TARGET/.env" ZTNMS_DB_APP_PASSWORD "$(random_string 32)"
fi
chmod 600 "$TARGET/.env"

# --- 3. images ---------------------------------------------------------------------------------
load_offline_images

if [[ -z "$(env_get ZTNMS_SECRET_KEY)" ]]; then
  key="$(docker run --rm --network none --entrypoint python "$APP_IMAGE" \
    -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  env_put "$TARGET/.env" ZTNMS_SECRET_KEY "$key"
  echo "   ZTNMS_SECRET_KEY generada (guárdela en un lugar seguro junto a los respaldos)."
fi

# --- 4. backup before update -------------------------------------------------------------------
if [[ $UPDATE -eq 1 && ! -f "$TARGET/docker-compose.yml" ]]; then
  # Only .env was copied here (restoring on a new server): there is no previous database to save.
  say "Se encontró $TARGET/.env sin instalación previa: se conserva (restauración en servidor nuevo)"
elif [[ $UPDATE -eq 1 ]]; then
  say "Respaldando la base de datos antes de migrar"
  compose up -d --wait zt-db
  stamp="$(date +%Y%m%d-%H%M%S)"
  dump="$TARGET/backups/ztnms-$OLD_VERSION-$stamp.dump"
  # The dump holds password hashes and encrypted secrets: create it 0600, like zt-backup does.
  ( umask 077; compose exec -T zt-db pg_dump -U "$(env_get ZTNMS_DB_USER)" -d "$(env_get ZTNMS_DB_NAME)" -Fc > "$dump" ) \
    || die "Falló el respaldo; no se continuó con la actualización."
  [[ -s "$dump" ]] || die "El respaldo quedó vacío; no se continuó."
  echo "   Respaldo: $dump ($(du -h "$dump" | cut -f1))"
fi

# --- 4b. last check before the first irreversible step (the migration) ------------------------------
# The acceptance covers the state that was reviewed. Preparing (.env, backup) can take minutes: if the
# accesses changed meanwhile the accepted report no longer describes what would be migrated.
if [[ $UPDATE -eq 1 && -n "${PF_ACCEPTED_ID:-}" && -z "${PF_RESUMED:-}" ]]; then
  rc=0
  pf_docker --verify-current "$PF_ACCEPTED_ID" --old-version "$OLD_VERSION" --dir /preflight || rc=$?
  if [[ $rc -ne 0 ]]; then
    echo "No se migró nada: el respaldo de este intento quedó en $TARGET/backups. Repita el chequeo y la aceptación." >&2
    exit "$rc"
  fi
  # a cut between migrating and writing VERSION must not make the next run read an already migrated base as «before»
  rev_now="$(pf_db_revisions)"
  [[ -n "$rev_now" ]] || { echo "No se pudo leer la revisión de la base: no se migró nada." >&2; exit 40; }
  kind=compatible; [[ -s "$PF_DIR/ack-$PF_ACCEPTED_ID.json" ]] && kind=ack
  printf '{"report_id": "%s", "from_version": "%s", "to_version": "%s", "kind": "%s", "revisions": "%s"}\n' \
    "$PF_ACCEPTED_ID" "$OLD_VERSION" "$VERSION" "$kind" "$rev_now" > "$PF_DIR/inprogress.json"
fi

# --- 5. start ----------------------------------------------------------------------------------
cp "$BUNDLE/docker-compose.yml" "$TARGET/docker-compose.yml"
cp "$BUNDLE/INSTALL.md" "$TARGET/INSTALL.md"
install -m 0755 "$BUNDLE/packaging/zt-backup.sh" "$BUNDLE/packaging/zt-restore.sh" "$TARGET/packaging/"
say "Iniciando zt-nms $VERSION (las migraciones corren solas)"
if ! compose up -d --wait --remove-orphans; then
  compose logs --no-color --tail 50 zt-migrate zt-api zt-worker zt-poller zt-trapd zt-backup >&2 || true
  die "zt-nms no quedó sano. Revise los logs: docker compose -p $PROJECT logs"
fi
echo "$VERSION" > "$TARGET/VERSION"
if [[ -n "${PF_ACCEPTED_ID:-}" ]]; then
  # --recheck compares with THIS update, not with whichever report was generated last
  printf '{"report_id": "%s", "from_version": "%s", "to_version": "%s"}\n' "$PF_ACCEPTED_ID" "$OLD_VERSION" "$VERSION" > "$PF_DIR/applied.json"
fi
rm -f "$PF_DIR/inprogress.json"

# --- 5b. what was foreseen vs what happened ----------------------------------------------------
# Service health (the wait above) and monitoring coverage are separate things: containers can be
# healthy with a node that lost its access. The comparison never changes anything.
pf_after
trap pf_on_exit EXIT

# --- 6. first admin ----------------------------------------------------------------------------
say "Usuario administrador"
if [[ $UPDATE -eq 1 ]]; then
  # Updates never touch users; this only creates one if somehow none is active.
  compose run --rm --no-deps -T zt-migrate create-admin --if-none --username "$ADMIN_USER"
elif [[ $INTERACTIVE -eq 1 ]]; then
  read -r -p "Nombre del administrador [$ADMIN_USER]: " answer
  ADMIN_USER="${answer:-$ADMIN_USER}"
  while true; do
    read -r -s -p "Contraseña (vacío = generar una temporal): " pw1; echo
    [[ -z "$pw1" ]] && break
    read -r -s -p "Repita la contraseña: " pw2; echo
    [[ "$pw1" == "$pw2" ]] && break
    echo "No coinciden, intente de nuevo."
  done
  if [[ -n "${pw1:-}" ]]; then
    printf '%s\n' "$pw1" | compose run --rm --no-deps -T zt-migrate create-admin --if-none \
      --username "$ADMIN_USER" --password-stdin
  else
    compose run --rm --no-deps -T zt-migrate create-admin --if-none --username "$ADMIN_USER"
  fi
else
  compose run --rm --no-deps -T zt-migrate create-admin --if-none --username "$ADMIN_USER"
fi

port="$(env_get ZTNMS_WEB_PORT)"
# hostname -I is not available everywhere (busybox); never fail the install for a hint.
ip="$( { hostname -I 2>/dev/null || true; } | awk '{print $1}')"
say "Listo: zt-nms $VERSION"
web_bind="$(env_get ZTNMS_WEB_BIND || true)"
if [[ "$(env_get ZTNMS_WEB_HTTPS || true)" == "true" ]]; then
  echo "   Web:      detrás de su proxy HTTPS → ${web_bind:-0.0.0.0}:${port:-8480} (cookie de sesión Secure)"
else
  echo "   Web:      http://${ip:-<ip-del-servidor>}:${port:-8480}/"
  if [[ "${web_bind:-0.0.0.0}" == "0.0.0.0" ]]; then
    echo "   AVISO:    la web va SIN cifrar y escucha en todas las interfaces. Use la red de gestión o un proxy HTTPS"
    echo "             (INSTALL.md, «Acceso web»): --web-bind <IP de gestión> o --https-proxy."
  fi
fi
echo "   Datos:    volumen Docker ${PROJECT}_pgdata · configuración: $TARGET/.env"
btime="$(env_get ZTNMS_BACKUP_TIME || true)"
echo "   Respaldos: $TARGET/backups (diario a las ${btime:-02:30}) · restaurar: ./packaging/zt-restore.sh"
echo "   Comandos: cd $TARGET && docker compose -p $PROJECT ps | logs | down"
pf_finish

