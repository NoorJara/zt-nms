# zt-lab/topo — SNMP + SSH/Telnet simulation of the interconnected lab nodes. LAB ONLY, never part of the product.
# Build context is lab/ (see docker-compose.lab.yml).
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends iproute2 iputils-arping \
 && rm -rf /var/lib/apt/lists/*

# Exact, hash-verified versions exported from uv.lock by `make lab-requirements` (same files as the
# two simulators it joins).
COPY snmpsim/requirements.txt /tmp/snmpsim-requirements.txt
COPY cli-sim/requirements.txt /tmp/cli-requirements.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/snmpsim-requirements.txt \
 && pip install --no-cache-dir --require-hashes -r /tmp/cli-requirements.txt

COPY snmpsim/entrypoint.sh /usr/local/bin/zt-snmpsim-entrypoint
COPY snmpsim/healthcheck.py /usr/local/bin/zt-snmpsim-healthcheck
COPY snmpsim/merge_overlay.py /usr/local/bin/zt-merge-overlay
COPY cli-sim/fake_device.py /usr/local/bin/zt-lab-cli
COPY topo/entrypoint.sh /usr/local/bin/zt-topo-entrypoint
COPY topo/topo_cli.py /usr/local/bin/zt-topo-cli
COPY topo/linkstate.py /usr/local/bin/zt-linkstate
COPY topo/topo_link.py /usr/local/bin/zt-topo-link
RUN chmod 0755 /usr/local/bin/zt-*

ENTRYPOINT ["/usr/local/bin/zt-topo-entrypoint"]
