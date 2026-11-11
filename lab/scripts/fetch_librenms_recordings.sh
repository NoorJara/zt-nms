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
  # Huawei (priority vendor): NE8000, NE40E/CX600-class, NE05E access, S-series and CE switches
  "vrp_ne8000-m8.snmprec 3decb9e7eea574238f7e37d557bd7ad169d6cb626b61f033bde8f51cca1e8677"
  "vrp_ne.snmprec ad826199c8cc1bd90c9edeaf7338434691351a5d2bc4c47aecb60b3400da80ca"
  "vrp_ne05e.snmprec 192ead3b2ffb2a1db40051c6542d83dc8683437bc2f318e22102a1ba4fb42fff"
  "vrp_5720.snmprec d7e3492d32b2956df40b655a0b4e50737af4fb45ec99b4a66a2a9a956180176a"
  "vrp_ce12804-entity.snmprec de5f7e63070e9100a067f8e0a315c450eaf9f61b3ba1d7bfea8f429b7ddaa88a"
  # Cisco
  "iosxe_asr920.snmprec c815e45aad8cbf4832cfe7ce780e90d979abd56b60301029b66cff8a948e35e5"
  # Raisecom
  "raisecom-ros.snmprec 42d4943c336263a620cd49210917aa2354c519ece475365baac877e9204c2d57"
  # Ericsson: IPOS router (SSR 8020) and MINI-LINK TN
  "ericsson-ipos_ssr8020.snmprec 2f636c55611bc78fef4d0950aa7f381c13531b8b590637ad07ff83bc26d3adb4"
  "ericsson-tn_tn.snmprec 0ef6a305d75d7fe86fe81e37d708baa74e7691ebc8cb106dd5de4595137f9232"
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
