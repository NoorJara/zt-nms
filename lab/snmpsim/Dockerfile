# zt-lab/snmpsim — SNMP agent simulator for the zt-nms lab. LAB ONLY, never part of the product.
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 iputils-arping \
 && rm -rf /var/lib/apt/lists/*

# Exact, hash-verified versions exported from uv.lock (`lab` group) by `make lab-requirements`.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt

COPY entrypoint.sh /usr/local/bin/zt-snmpsim-entrypoint
COPY healthcheck.py /usr/local/bin/zt-snmpsim-healthcheck
COPY merge_overlay.py /usr/local/bin/zt-merge-overlay
RUN chmod 0755 /usr/local/bin/zt-snmpsim-entrypoint /usr/local/bin/zt-snmpsim-healthcheck

# Recordings and nodes.conf are mounted read-only at runtime (/recordings, /etc/zt-lab).
ENTRYPOINT ["/usr/local/bin/zt-snmpsim-entrypoint"]
