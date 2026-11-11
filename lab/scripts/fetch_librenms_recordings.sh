#!/usr/bin/env bash
# Download a pinned subset of LibreNMS snmpsim recordings (real device walks) for the lab.
# License: GPL-3.0 (LibreNMS). LAB TEST DATA ONLY — never packaged into the zt-nms product.
# Files land in lab/recordings/librenms/ (gitignored). Each file is verified by sha256.
set -euo pipefail

LIBRENMS_COMMIT="b05a9252a79524fa7230ad71cd62dd96b1ed25d0"   # librenms master, 2026-11-11
BASE_URL="https://raw.githubusercontent.com/librenms/librenms/${LIBRENMS_COMMIT}/tests/snmpsim"
DEST="$(cd "$(dirname "$0")/.." && pwd)/recordings/librenms"

# file  sha256
FILES=(
  "vrp_ne8000-m8.snmprec 3decb9e7eea574238f7e37d557bd7ad169d6cb626b61f033bde8f51cca1e8677"
  "iosxe_asr920.snmprec  c815e45aad8cbf4832cfe7ce780e90d979abd56b60301029b66cff8a948e35e5"
)

mkdir -p "$DEST"
for entry in "${FILES[@]}"; do
  read -r name sum <<<"$entry"
  target="$DEST/$name"
  if [[ -f "$target" ]] && echo "$sum  $target" | sha256sum -c --quiet - 2>/dev/null; then
    echo "ok (cached): $name"
    continue
  fi
  tmp="$(mktemp "$DEST/.${name}.XXXX")"
  curl -fsSL --retry 3 -o "$tmp" "$BASE_URL/$name"
  if ! echo "$sum  $tmp" | sha256sum -c --quiet -; then
    rm -f "$tmp"
    echo "checksum mismatch for $name" >&2
    exit 1
  fi
  mv "$tmp" "$target"
  echo "downloaded: $name"
done
