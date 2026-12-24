#!/usr/bin/env bash
# zt-nms installer / updater. Run from the extracted bundle or registry-installer directory:
#
#   sudo ./install.sh                         # interactive install or update in /opt/zt-nms
#   sudo ./install.sh --non-interactive       # no prompts; a one-time admin password is printed
#   ./install.sh --dir /srv/zt-nms --web-port 8480 --admin-user admin
#   sudo ./install.sh --web-bind 10.20.0.5    # fresh install: web only on the management interface
#   sudo ./install.sh --https-proxy           # fresh install: web behind an HTTPS reverse proxy
#                                             # (127.0.0.1, or --web-bind IP) with a Secure session cookie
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
PROJECT="${ZTNMS_PROJECT:-zt-nms}"
# Defaults of ZTNMS_MODULES shipped by earlier versions (extglob case pattern). Extend it on every
# release: 0.1.0 = about, 0.2.0 = about,snmp,discovery, 0.3.0/0.4.0 = about,snmp,discovery,mibdb,
# 0.5.0/0.6.0 = about,snmp,discovery,mibdb,cli,topology,validators, 0.7.0 = ...,poller,
# 0.8.0/0.9.0 = ...,poller,alerting, 0.10.0-0.12.0 = ...,topology,selfhealth,validators,poller,alerting,
# 0.13.0-0.14.0 = ...,selfhealth,datasources,validators,poller,alerting (adds ai from 0.14.0 on).
shopt -s extglob
PREVIOUS_DEFAULT_MODULES_PATTERN="@(about|about,snmp,discovery|about,snmp,discovery,mibdb|about,snmp,discovery,mibdb,cli,topology,validators|about,snmp,discovery,mibdb,cli,topology,validators,poller|about,snmp,discovery,mibdb,cli,topology,validators,poller,alerting|about,snmp,discovery,mibdb,cli,topology,selfhealth,validators,poller,alerting|about,snmp,discovery,mibdb,cli,topology,selfhealth,datasources,validators,poller,alerting)"

usage() { sed -n '2,16p' "$0"; exit "${1:-0}"; }
say() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir) TARGET="$2"; shift 2 ;;
    --non-interactive) INTERACTIVE=0; shift ;;
    --admin-user) ADMIN_USER="$2"; shift 2 ;;
    --web-port) WEB_PORT="$2"; shift 2 ;;
    --web-bind) WEB_BIND="$2"; shift 2 ;;
    --https-proxy) HTTPS_PROXY=1; shift ;;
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
random_string() { tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1" || true; }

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
  sed -e "s|^ZTNMS_DB_PASSWORD=.*|ZTNMS_DB_PASSWORD=$(random_string 32)|" \
      -e "s|^ZTNMS_WEB_PORT=.*|ZTNMS_WEB_PORT=$WEB_PORT|" \
      -e "s|^ZTNMS_ENV=.*|ZTNMS_ENV=prod|" \
      "$BUNDLE/.env.example" > "$TARGET/.env"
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
  sed -i -e "s|^ZTNMS_DB_APP_USER=.*|ZTNMS_DB_APP_USER=ztnms_app|" \
         -e "s|^ZTNMS_DB_APP_PASSWORD=.*|ZTNMS_DB_APP_PASSWORD=$(random_string 32)|" "$TARGET/.env"
fi
chmod 600 "$TARGET/.env"

# --- 3. images ---------------------------------------------------------------------------------
if [[ ! -f "$BUNDLE/images/APP_IMAGE" ]]; then
  say "Cargando imágenes (sin internet)"
  gunzip -c "$BUNDLE/images/zt-db.tar.gz" | docker load
  gunzip -c "$BUNDLE/images/zt-nms.tar.gz" | docker load
fi

if [[ -z "$(env_get ZTNMS_SECRET_KEY)" ]]; then
  key="$(docker run --rm --network none --entrypoint python "$APP_IMAGE" \
    -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  sed -i "s|^ZTNMS_SECRET_KEY=.*|ZTNMS_SECRET_KEY=$key|" "$TARGET/.env"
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
