#!/usr/bin/env bash
# Development only: (re)download the standard MIB modules shipped with zt-nms (mibs/ietf/).
# Source: the pysnmp MIB mirror (plain ASN.1 text of IETF/IANA modules). Never from LibreNMS.
# After a download, review the diff and commit mibs/ietf/ together with its SHA256SUMS.
# The product never downloads MIBs: these files are compiled into the image at build time.
set -euo pipefail
cd "$(dirname "$0")/../mibs/ietf"
MIRROR="${MIB_MIRROR:-https://mibs.pysnmp.com/asn1}"
mapfile -t NAMES < <(grep -v -E '^\s*(#|$)' MODULES)
for name in "${NAMES[@]}"; do
  [[ "$name" =~ ^[A-Za-z][A-Za-z0-9-]*$ ]] || { echo "bad module name: $name" >&2; exit 2; }
  curl -fsS --max-time 30 -o "$name.tmp" "$MIRROR/$name" || { echo "FAILED: $name" >&2; rm -f "$name.tmp"; exit 1; }
  mv "$name.tmp" "$name"
done
sha256sum "${NAMES[@]}" > SHA256SUMS
echo "${#NAMES[@]} modules -> mibs/ietf (review and commit)"
