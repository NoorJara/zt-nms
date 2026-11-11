#!/usr/bin/env bash
# SNMPv3 lab node: real net-snmp snmpd that authenticates v3 users (empty context, like real devices)
# and proxies every request to a snmpsim node over v2c (PROXY_TARGET / PROXY_COMMUNITY).
# Users come from /etc/zt-lab/v3-users.conf:  <user> <level> [<auth-proto> <auth-pass> [<priv-proto> <priv-pass>]]
# LAB ONLY: the passwords are lab fixtures, not secrets.
set -euo pipefail

USERS_CONF="${USERS_CONF:-/etc/zt-lab/v3-users.conf}"
: "${PROXY_TARGET:?set PROXY_TARGET (snmpsim node IP)}"
: "${PROXY_COMMUNITY:?set PROXY_COMMUNITY}"
PERSIST=/var/lib/snmp
mkdir -p "$PERSIST" /etc/snmp
: > "$PERSIST/snmpd.conf"

{
  echo "agentaddress udp:0.0.0.0:161"
  echo "# No v1/v2c access: this node only speaks SNMPv3."
  echo "engineIDType 3"
} > /etc/snmp/snmpd.conf

while read -r user level auth_proto auth_pass priv_proto priv_pass; do
  [[ -z "${user:-}" || "$user" == \#* ]] && continue
  case "$level" in
    noAuthNoPriv) echo "createUser $user" >> "$PERSIST/snmpd.conf"; mode=noauth ;;
    authNoPriv)   echo "createUser $user $auth_proto \"$auth_pass\"" >> "$PERSIST/snmpd.conf"; mode=auth ;;
    authPriv)     echo "createUser $user $auth_proto \"$auth_pass\" $priv_proto \"$priv_pass\"" >> "$PERSIST/snmpd.conf"; mode=priv ;;
    *) echo "bad level for $user: $level" >&2; exit 1 ;;
  esac
  echo "rouser -s usm $user $mode" >> /etc/snmp/snmpd.conf
  echo "v3 user: $user ($level ${auth_proto:-} ${priv_proto:-})"
done < "$USERS_CONF"

# Both top-level arcs: .1.3 (internet: MIB-2, enterprises) and .1.0 (iso std, e.g. LLDP-MIB .1.0.8802).
for subtree in .1.0 .1.3; do
  echo "proxy -v 2c -c $PROXY_COMMUNITY $PROXY_TARGET $subtree" >> /etc/snmp/snmpd.conf
done
echo "proxying all OIDs to $PROXY_TARGET (community $PROXY_COMMUNITY)"

# -I: initialise only what a v3 proxy needs, so no local MIB (system, interfaces, host...) shadows the
# proxied data. The SNMP framework/USM/VACM MIBs stay local, as on a real agent.
# No -C: snmpd must also read its persistent file, where the createUser lines are.
export MIBS=""  # the agent does not need MIB files; avoids parser noise in the log
exec snmpd -f -Lo \
  -I "${SNMPD_MODULES:-proxy,usmConf,usmUser,usmStats,vacm_conf,vacm_vars,vacm_context,snmpEngine,snmpMPDStats}" \
  "$@"
