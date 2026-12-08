#!/usr/bin/env bash
# Revisión de una entrega por Codex (ChatGPT), en SOLO LECTURA. Desde 2026-12-07 es el único revisor:
# funcional y de seguridad, cada uno con su encargo. Claude Code implementa y prueba.
#
# Uso: scripts/revision_codex.sh <commit> <base> <carpeta-de-salida> <encargo.txt> [recorrido.md]
#   - copia limpia del commit (git archive: solo archivos versionados, sin .env ni dist/);
#   - evidencia/cambio.diff = diff base..commit de src, tests, tools y scripts; evidencia/recorrido.md si se indica;
#   - salida: <carpeta>/codex-informe.md, codex.log, codex.exit, copia (ruta de la copia).
# Nunca edita el repositorio, no usa Docker ni red hacia equipos; no lanza ningún otro revisor.
set -euo pipefail
[ "$#" -ge 4 ] || { sed -n '2,9p' "$0"; exit 2; }
COMMIT="$1"; BASE="$2"; OUT="$3"; BRIEF="$4"; TRAIL="${5:-}"
cd "$(git rev-parse --show-toplevel)"
git rev-parse --verify -q "$COMMIT^{commit}" >/dev/null || { echo "commit desconocido: $COMMIT" >&2; exit 2; }
git rev-parse --verify -q "$BASE^{commit}" >/dev/null || { echo "base desconocida: $BASE" >&2; exit 2; }
[ -f "$BRIEF" ] || { echo "falta el encargo: $BRIEF" >&2; exit 2; }
command -v "${CODEX_BIN:-$HOME/.local/bin/codex}" >/dev/null || { echo "Codex no está disponible" >&2; exit 3; }
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
REVIEWS="${REVIEWS_DIR:-$HOME/.local/share/codex-gemini-pilot/reviews}"
mkdir -p "$REVIEWS"; COPY="$(mktemp -d "$REVIEWS/current.XXXXXXXXXX")"
git archive "$COMMIT" | tar -x -C "$COPY"
mkdir "$COPY/evidencia"
git diff "$BASE" "$COMMIT" -- src tests tools scripts > "$COPY/evidencia/cambio.diff"
[ -n "$TRAIL" ] && cp "$TRAIL" "$COPY/evidencia/recorrido.md"
echo "$COPY" > "$OUT/copia"; rm -f "$OUT/codex.exit"
env -u OPENAI_API_KEY "${CODEX_BIN:-$HOME/.local/bin/codex}" exec --ignore-user-config --skip-git-repo-check \
  --sandbox read-only -C "$COPY" -o "$OUT/codex-informe.md" - < "$BRIEF" > "$OUT/codex.log" 2>&1 \
  && echo 0 > "$OUT/codex.exit" || echo $? > "$OUT/codex.exit"
cat "$OUT/codex.exit"
