#!/usr/bin/env bash
# Build the offline installation bundle: dist/zt-nms-<version>-offline.tar.gz
#
#   scripts/build_bundle.sh [version]      (default: version from pyproject.toml)
#
# Contents: docker images (docker save), docker-compose.yml with the image tag fixed, .env.example,
# install.sh, packaging/zt-backup.sh + zt-restore.sh, INSTALL.md, VERSION and SHA256SUMS.
# The target server needs Docker + Compose only; nothing is downloaded during installation.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
VERSION="${1:-$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)}"
[[ "$VERSION" =~ ^[0-9A-Za-z][0-9A-Za-z.+_-]*$ ]] || { echo "invalid version: $VERSION" >&2; exit 2; }
DB_IMAGE="$(sed -n 's/^ *image: \(timescale\/timescaledb-ha:[^ ]*\).*/\1/p' docker-compose.yml | head -1)"
[[ -n "$DB_IMAGE" ]] || { echo "cannot find the database image in docker-compose.yml" >&2; exit 1; }

NAME="zt-nms-$VERSION"
OUT="dist/$NAME-offline.tar.gz"
mkdir -p dist
# Hold one lock through image tagging, packing and publication.
exec 9<dist
flock 9
if [[ -e "$OUT" || -L "$OUT" || -e "$OUT.sha256" || -L "$OUT.sha256" ]]; then
    echo "bundle or checksum already exists for $VERSION; choose a new version" >&2
    exit 2
fi
WORK="$(mktemp -d "dist/.$NAME.XXXXXX")"
cleanup() {
    if [[ ! "$OUT" -ef "$WORK/bundle.tar.gz" && "$OUT.sha256" -ef "$WORK/bundle.sha256" ]]; then
        rm -- "$OUT.sha256"
    fi
    rm -rf -- "$WORK"
}
trap cleanup EXIT
STAGE="$WORK/$NAME"

echo "==> building image zt-nms:$VERSION"
docker build --build-arg "ZTNMS_VERSION=$VERSION" -t "zt-nms:$VERSION" .

echo "==> staging $STAGE"
mkdir -p "$STAGE/images"
sed "s/\${ZTNMS_VERSION:-dev}/$VERSION/" docker-compose.yml > "$STAGE/docker-compose.yml"
grep -q "image: zt-nms:$VERSION" "$STAGE/docker-compose.yml" || { echo "image tag not set in compose" >&2; exit 1; }
cp .env.example "$STAGE/.env.example"
cp packaging/install.sh "$STAGE/install.sh"
chmod 0755 "$STAGE/install.sh"
mkdir -p "$STAGE/packaging"
install -m 0755 packaging/zt-backup.sh packaging/zt-restore.sh "$STAGE/packaging/"
cp docs/INSTALL.md "$STAGE/INSTALL.md"
echo "$VERSION" > "$STAGE/VERSION"
echo "$DB_IMAGE" > "$STAGE/images/DB_IMAGE"

echo "==> saving images (this takes a while)"
docker image inspect "$DB_IMAGE" >/dev/null 2>&1 || docker pull "$DB_IMAGE"
docker save "zt-nms:$VERSION" | gzip -1 > "$STAGE/images/zt-nms.tar.gz"
docker save "$DB_IMAGE" | gzip -1 > "$STAGE/images/zt-db.tar.gz"

(cd "$STAGE" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)

echo "==> packing $OUT"
tar -C "$WORK" -czf "$WORK/bundle.tar.gz" "$NAME"
checksum="$(sha256sum < "$WORK/bundle.tar.gz")"
printf '%s  %s\n' "${checksum%% *}" "$OUT" > "$WORK/bundle.sha256"
# Publish the archive last so a visible archive always has its checksum.
ln -T -- "$WORK/bundle.sha256" "$OUT.sha256"
ln -T -- "$WORK/bundle.tar.gz" "$OUT"
cat "$OUT.sha256"
du -h "$OUT"
