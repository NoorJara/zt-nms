# zt-nms — single image, one role per container (ZTNMS_ROLE: api | migrate | poller | trapd | worker).
# Build:  docker build --build-arg ZTNMS_VERSION=0.1.0 -t zt-nms:0.1.0 .

FROM ghcr.io/astral-sh/uv:0.13.5 AS uv

FROM python:3.12.15-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
# Dependencies first (cached layer), then the project itself.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable
# Standard MIBs (IETF/IANA): compiled here so a broken module fails the build, not the install.
COPY mibs/ietf /opt/ztnms/mibs/ietf
RUN /opt/venv/bin/python -m ztnms.modules.mibdb.store build /opt/ztnms/mibs/ietf \
        /opt/ztnms/mibs/ietf-compiled.json

# The installer of a published image (empty for local and offline-bundle builds, where the bundle
# is the installer). ZTNMS_IMAGE_REF is the reference a server pulls, e.g. ghcr.io/owner/zt-nms:1.0.0
FROM build AS kit
ARG ZTNMS_VERSION=dev
ARG ZTNMS_IMAGE_REF=""
COPY docker-compose.yml .env.example /kit-src/
COPY docs/INSTALL.md /kit-src/docs/
COPY packaging/make-kit.sh packaging/install.sh packaging/zt-backup.sh packaging/zt-restore.sh /kit-src/packaging/
RUN mkdir -p /kit && if [ -n "$ZTNMS_IMAGE_REF" ]; then \
        sh /kit-src/packaging/make-kit.sh /kit-src "$ZTNMS_VERSION" "$ZTNMS_IMAGE_REF" /kit/kit.tar; fi

FROM python:3.12.15-slim-trixie AS runtime
ARG ZTNMS_VERSION=dev
LABEL org.opencontainers.image.title="zt-nms" \
      org.opencontainers.image.version="${ZTNMS_VERSION}"
# Offline OCR for scanned manuals (ADR-027 D3): Tesseract with English and Spanish models.
# 7-Zip unpacks compiled HTML help (.chm) manuals (ADR-028).
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa \
        7zip \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 10001 ztnms \
 && useradd --system --uid 10001 --gid ztnms --home-dir /nonexistent --shell /usr/sbin/nologin ztnms
COPY --from=build /opt/venv /opt/venv
# Vendor/family profiles: YAML data, editable without rebuilding code (ZTNMS_PROFILES_DIR).
COPY profiles /opt/ztnms/profiles
# Validator thresholds (data, not code; ZTNMS_VALIDATIONS_DIR).
COPY validations /opt/ztnms/validations
# Default alert rules (data, not code; ZTNMS_ALERTS_DIR).
COPY alerts /opt/ztnms/alerts
# Shipped MIB sources (dependencies of imported vendor MIBs) and their compiled snapshot.
COPY --from=build /opt/ztnms/mibs /opt/ztnms/mibs
COPY --from=kit /kit /opt/ztnms
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    ZTNMS_IMAGE_VERSION=${ZTNMS_VERSION} \
    ZTNMS_PROFILES_DIR=/opt/ztnms/profiles \
    ZTNMS_VALIDATIONS_DIR=/opt/ztnms/validations \
    ZTNMS_ALERTS_DIR=/opt/ztnms/alerts \
    ZTNMS_MIBS_DIR=/opt/ztnms/mibs
USER 10001:10001
EXPOSE 8480
ENTRYPOINT ["ztnms"]
CMD ["run"]
