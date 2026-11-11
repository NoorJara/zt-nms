# Clean "server" for installation tests: Docker Engine (dind) + the basic tools any Linux server has.
# Used only by scripts/test_install.sh / test_upgrade.sh. Never part of the product.
FROM docker:29.9.2-dind
RUN apk add --no-cache bash coreutils iproute2 gzip tar curl
