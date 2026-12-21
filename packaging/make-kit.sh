#!/bin/sh
# Assemble the installer of a published image (built inside the Dockerfile):
#   make-kit.sh <source dir> <version> <image reference> <output.tar>
set -eu
src="$1" version="$2" image="$3" out="$4"
name="zt-nms-$version"
work="$(mktemp -d)"
kit="$work/$name"
mkdir -p "$kit/images" "$kit/packaging"
sed "s|zt-nms:\${ZTNMS_VERSION:-dev}|$image|" "$src/docker-compose.yml" > "$kit/docker-compose.yml"
grep -q "image: $image\$" "$kit/docker-compose.yml" || { echo "image not set in compose" >&2; exit 1; }
db="$(sed -n 's/^ *image: \(timescale\/timescaledb-ha:[^ ]*\).*/\1/p' "$src/docker-compose.yml" | head -1)"
[ -n "$db" ] || { echo "cannot find the database image" >&2; exit 1; }
echo "$db" > "$kit/images/DB_IMAGE"
echo "$image" > "$kit/images/APP_IMAGE"
echo "$version" > "$kit/VERSION"
cp "$src/.env.example" "$kit/.env.example"
cp "$src/docs/INSTALL.md" "$kit/INSTALL.md"
install -m 0755 "$src/packaging/install.sh" "$kit/install.sh"
install -m 0755 "$src/packaging/zt-backup.sh" "$src/packaging/zt-restore.sh" "$kit/packaging/"
(cd "$kit" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -C "$work" --owner=0 --group=0 --numeric-owner -cf "$out" "$name"
rm -rf "$work"
