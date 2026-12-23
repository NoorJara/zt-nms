#!/usr/bin/env bash
# preparar_servidor.sh — Prepara la VM de DESARROLLO/LABORATORIO de zt-nms (Ubuntu 22.04/24.04).
#
# Qué hace (idempotente: se puede correr varias veces):
#   1. Ajusta límites del kernel y de archivos abiertos (polling SNMP masivo, traps UDP, containerlab)
#   2. Instala paquetes base: net-snmp (snmpwalk/snmptrapd), cliente PostgreSQL, jq, build tools
#   3. Instala uv + Python 3.12 (sin tocar el Python del sistema)
#   4. Instala containerlab
#   5. Instala Claude Code (instalador nativo, sin Node)
#
# Qué NO hace:
#   - No detiene, borra ni modifica contenedores, imágenes, volúmenes o redes Docker existentes
#   - No reinicia Docker
#   - No toca el contenedor de Ollama ni ningún otro proyecto
#
# Uso:  bash scripts/preparar_servidor.sh        (pide sudo cuando lo necesita)

set -euo pipefail

log()  { printf '\n\033[1;34m[zt-nms]\033[0m %s\n' "$*"; }
ok()   { printf '  \033[1;32mOK\033[0m %s\n' "$*"; }
warn() { printf '  \033[1;33mAVISO\033[0m %s\n' "$*"; }
have() { command -v "$1" >/dev/null 2>&1; }

if [ "$(id -u)" -eq 0 ]; then
  warn "Corre este script con tu usuario normal (usa sudo internamente). uv y Claude Code se instalan por usuario."
  exit 1
fi

# ---------------------------------------------------------------------------
log "1/5 Límites del sistema"
# ---------------------------------------------------------------------------
SYSCTL_FILE=/etc/sysctl.d/90-zt-nms.conf
sudo tee "$SYSCTL_FILE" >/dev/null <<'EOF'
# zt-nms: buffers UDP para ráfagas de traps y miles de respuestas SNMP
net.core.rmem_max = 26214400
net.core.rmem_default = 1048576
net.core.wmem_max = 26214400
net.core.netdev_max_backlog = 5000
# containerlab + muchos contenedores
fs.inotify.max_user_instances = 1024
fs.inotify.max_user_watches = 524288
# más puertos efímeros para polling concurrente
net.ipv4.ip_local_port_range = 15000 64999
EOF
sudo sysctl --system >/dev/null
ok "sysctl aplicado ($SYSCTL_FILE)"

LIMITS_FILE=/etc/security/limits.d/90-zt-nms.conf
sudo tee "$LIMITS_FILE" >/dev/null <<EOF
# zt-nms: archivos abiertos (sockets SNMP)
$(whoami) soft nofile 65535
$(whoami) hard nofile 65535
EOF
ok "nofile=65535 para $(whoami) ($LIMITS_FILE) — se aplica al volver a iniciar sesión"

# ---------------------------------------------------------------------------
log "2/5 Paquetes base"
# ---------------------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -qq
sudo apt-get install -y -qq \
  snmp snmptrapd postgresql-client jq curl ca-certificates git \
  build-essential tcpdump iproute2 >/dev/null
ok "snmp, snmptrapd, postgresql-client, jq, tcpdump, build-essential"
# snmptrapd del sistema NO debe ocupar el puerto 162 (lo usará zt-nms / el lab)
if systemctl is-enabled snmptrapd >/dev/null 2>&1; then
  sudo systemctl disable --now snmptrapd >/dev/null 2>&1 || true
  ok "servicio snmptrapd del sistema deshabilitado (solo usamos el binario para depurar)"
fi

# ---------------------------------------------------------------------------
log "3/5 uv + Python 3.12"
# ---------------------------------------------------------------------------
if ! have uv && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.12 >/dev/null
ok "uv $(uv --version | awk '{print $2}') + Python $(uv python find 3.12 | xargs -I{} {} --version | awk '{print $2}')"

# ---------------------------------------------------------------------------
log "4/5 containerlab"
# ---------------------------------------------------------------------------
if ! have containerlab; then
  bash -c "$(curl -sL https://get.containerlab.dev)"
fi
ok "containerlab $(containerlab version 2>/dev/null | awk '/version:/{print $2; exit}')"

# ---------------------------------------------------------------------------
log "5/5 Claude Code"
# ---------------------------------------------------------------------------
if ! have claude && [ ! -x "$HOME/.local/bin/claude" ]; then
  curl -fsSL https://claude.ai/install.sh | bash
fi
ok "claude instalado (primer uso: ejecuta 'claude' dentro del repo y autentica)"

# ---------------------------------------------------------------------------
log "Verificación"
# ---------------------------------------------------------------------------
for c in uv containerlab claude snmpwalk psql docker git; do
  if have "$c" || [ -x "$HOME/.local/bin/$c" ]; then ok "$c"; else warn "$c no encontrado en PATH"; fi
done
docker info >/dev/null 2>&1 && ok "docker accesible sin sudo" || warn "docker requiere sudo (agrega tu usuario al grupo docker)"
echo
echo "Contenedores existentes (NO se tocaron):"
docker ps -a --format '  {{.Names}}  ({{.Status}})' 2>/dev/null || true

cat <<'EOF'

Listo. Siguientes pasos:
  1. Cierra sesión y vuelve a entrar (para nofile=65535 y el PATH de ~/.local/bin)
  2. cd ~/zt-nms && git init && git add -A && git commit -m "kit de arranque"
  3. claude      # dentro del repo; lee las instrucciones del proyecto y parte por el hito M0 de docs/ROADMAP.md
EOF
