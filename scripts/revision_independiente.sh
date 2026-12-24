#!/usr/bin/env bash
# Revisión independiente de una entrega, en SOLO LECTURA: funcional y de seguridad, cada una con su encargo.
# Quien revisa no es quien implementa. El revisor es un programa de línea de comandos que se indica con REVIEWER_BIN
# y que acepta `exec --sandbox read-only -C <carpeta> -o <informe> -` (el encargo llega por la entrada estándar).
#
# Uso: REVIEWER_BIN=/ruta/al/revisor scripts/revision_independiente.sh <commit> <base> <carpeta-de-salida> <encargo.txt> [recorrido.md]
#   - copia limpia del commit (git archive: solo archivos versionados, sin .env ni dist/);
#   - evidencia/cambio.diff = diff base..commit de src, tests, tools y scripts; evidencia/recorrido.md si se indica;
#   - salida: <carpeta>/informe.md, revision.log, revision.exit, copia (ruta de la copia).
# Nunca edita el repositorio, no usa Docker ni red hacia equipos.
set -euo pipefail
[ "$#" -ge 4 ] || { sed -n '2,10p' "$0"; exit 2; }
COMMIT="$1"; BASE="$2"; OUT="$3"; BRIEF="$4"; TRAIL="${5:-}"
cd "$(git rev-parse --show-toplevel)"
git rev-parse --verify -q "$COMMIT^{commit}" >/dev/null || { echo "commit desconocido: $COMMIT" >&2; exit 2; }
git rev-parse --verify -q "$BASE^{commit}" >/dev/null || { echo "base desconocida: $BASE" >&2; exit 2; }
[ -f "$BRIEF" ] || { echo "falta el encargo: $BRIEF" >&2; exit 2; }
REVIEWER="${REVIEWER_BIN:-}"
[ -n "$REVIEWER" ] && command -v "$REVIEWER" >/dev/null || { echo "el revisor no está disponible (defina REVIEWER_BIN)" >&2; exit 3; }
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
REVIEWS="${REVIEWS_DIR:-$HOME/.local/share/zt-nms/reviews}"
mkdir -p "$REVIEWS"; COPY="$(mktemp -d "$REVIEWS/current.XXXXXXXXXX")"
git archive "$COMMIT" | tar -x -C "$COPY"
mkdir "$COPY/evidencia"
git diff "$BASE" "$COMMIT" -- src tests tools scripts > "$COPY/evidencia/cambio.diff"
[ -n "$TRAIL" ] && cp "$TRAIL" "$COPY/evidencia/recorrido.md"
echo "$COPY" > "$OUT/copia"; rm -f "$OUT/revision.exit"
"$REVIEWER" exec --ignore-user-config --skip-git-repo-check \
  --sandbox read-only -C "$COPY" -o "$OUT/informe.md" - < "$BRIEF" > "$OUT/revision.log" 2>&1 \
  && echo 0 > "$OUT/revision.exit" || echo $? > "$OUT/revision.exit"
cat "$OUT/revision.exit"
