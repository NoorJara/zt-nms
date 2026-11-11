# zt-lab/snmpd-v3 — real net-snmp agent for SNMPv3 lab nodes. LAB ONLY.
# Authenticates v3 (empty context, as real devices) and proxies the data to a snmpsim node over v2c,
# so the v3 node has the identity and data of a real recording.
FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends snmpd snmp iproute2 \
 && rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /usr/local/bin/zt-snmpd-v3-entrypoint
RUN chmod 0755 /usr/local/bin/zt-snmpd-v3-entrypoint
ENTRYPOINT ["/usr/local/bin/zt-snmpd-v3-entrypoint"]
