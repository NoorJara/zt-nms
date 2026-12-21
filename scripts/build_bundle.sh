#!/usr/bin/env bash
# Build the offline installation bundle: dist/zt-nms-<version>-offline.tar.gz
#
#   scripts/build_bundle.sh [version]      (default: version from pyproject.toml)
#
# Contents: docker images (docker save), docker-compose.yml with the image tag fixed, .env.example,
# install.sh, backup/restore scripts, INSTALL.md, VERSION, MANIFEST.json and SHA256SUMS.
# The target server needs Docker + Compose only; nothing is downloaded during installation.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
COMMIT="$(git rev-parse --verify HEAD)"
VERSION="${1:-$(git show "$COMMIT:pyproject.toml" | sed -n 's/^version = "\(.*\)"/\1/p' | head -1)}"
[[ "$VERSION" =~ ^[0-9A-Za-z][0-9A-Za-z.+_-]*$ ]] || { echo "invalid version: $VERSION" >&2; exit 2; }
EPOCH="$(git show -s --format=%ct "$COMMIT")"
DB_IMAGE="$(git show "$COMMIT:docker-compose.yml" | sed -n 's/^ *image: \(timescale\/timescaledb-ha:[^ ]*\).*/\1/p' | head -1)"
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
SOURCE="$WORK/source"
mkdir "$SOURCE"
git archive "$COMMIT" -- Dockerfile .dockerignore pyproject.toml uv.lock src profiles validations alerts \
    mibs/ietf docker-compose.yml .env.example packaging/install.sh packaging/make-kit.sh packaging/zt-backup.sh \
    packaging/zt-restore.sh docs/INSTALL.md |
    tar -x --same-permissions --no-same-owner -C "$SOURCE"

echo "==> building image zt-nms:$VERSION"
docker build --build-arg "ZTNMS_VERSION=$VERSION" --build-arg "SOURCE_DATE_EPOCH=$EPOCH" \
    --label "org.opencontainers.image.revision=$COMMIT" -t "zt-nms:$VERSION" "$SOURCE"

echo "==> staging $STAGE"
mkdir -p "$STAGE/images"
sed "s/\${ZTNMS_VERSION:-dev}/$VERSION/" "$SOURCE/docker-compose.yml" > "$STAGE/docker-compose.yml"
grep -q "image: zt-nms:$VERSION" "$STAGE/docker-compose.yml" || { echo "image tag not set in compose" >&2; exit 1; }
cp "$SOURCE/.env.example" "$STAGE/.env.example"
cp "$SOURCE/packaging/install.sh" "$STAGE/install.sh"
chmod 0755 "$STAGE/install.sh"
mkdir -p "$STAGE/packaging"
install -m 0755 "$SOURCE/packaging/zt-backup.sh" "$SOURCE/packaging/zt-restore.sh" "$STAGE/packaging/"
cp "$SOURCE/docs/INSTALL.md" "$STAGE/INSTALL.md"
echo "$VERSION" > "$STAGE/VERSION"
echo "$DB_IMAGE" > "$STAGE/images/DB_IMAGE"

echo "==> saving images (this takes a while)"
docker image inspect "$DB_IMAGE" >/dev/null 2>&1 || docker pull "$DB_IMAGE"
APP_ID="$(docker image inspect -f '{{.Id}}' "zt-nms:$VERSION")"
DB_ID="$(docker image inspect -f '{{.Id}}' "$DB_IMAGE")"
printf '{"version":"%s","commit":"%s","source_date_epoch":%s,"app_image":"%s","app_image_id":"%s","db_image":"%s","db_image_id":"%s"}\n' \
    "$VERSION" "$COMMIT" "$EPOCH" "zt-nms:$VERSION" "$APP_ID" "$DB_IMAGE" "$DB_ID" > "$STAGE/MANIFEST.json"
docker save "zt-nms:$VERSION" | gzip -n -1 > "$STAGE/images/zt-nms.tar.gz"
docker save "$DB_IMAGE" | gzip -n -1 > "$STAGE/images/zt-db.tar.gz"

(cd "$STAGE" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)

echo "==> packing $OUT"
LC_ALL=C tar -C "$WORK" --sort=name --mtime="@$EPOCH" --owner=0 --group=0 --numeric-owner \
    -cf - "$NAME" | gzip -n > "$WORK/bundle.tar.gz"
checksum="$(sha256sum < "$WORK/bundle.tar.gz")"
printf '%s  %s\n' "${checksum%% *}" "$OUT" > "$WORK/bundle.sha256"
# Publish the archive last so a visible archive always has its checksum.
ln -T -- "$WORK/bundle.sha256" "$OUT.sha256"
ln -T -- "$WORK/bundle.tar.gz" "$OUT"
cat "$OUT.sha256"
du -h "$OUT"
