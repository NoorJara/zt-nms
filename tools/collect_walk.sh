#!/usr/bin/env bash
# zt-nms — collect a SAFE, bounded SNMP walk from a real node (read-only).
#
# WARNING: the walk and everything made from it (also after tools/anonymize_walk.py) are for use
# INSIDE THE OPERATOR'S NETWORK ONLY. Do not send them outside: customer and circuit names, neighbours
# and addresses can survive anonymizing. To share the structure of the Huawei tables use
# tools/summarize_walk.py, which prints no value of the device.
#
# Only net-snmp (snmpbulkwalk) + bash/coreutils are needed: runs on a server without internet.
# Walks only the branches listed below (no full-tree walk, no routing tables, no BGP path attributes,
# no OSPF LSDB), with per-request timeout, a time limit per branch and a pause between branches.
#
# Usage:
#   tools/collect_walk.sh --host 10.0.0.1 --out ne40e-sitio1                      # v2c, asks community
#   tools/collect_walk.sh --host 10.0.0.1 --out pe1 -v 3 --user ops --level authPriv \
#                         --auth SHA-256 --priv AES-128                           # v3, asks passphrases
#   tools/collect_walk.sh --host 10.0.0.1 --out pe1 --solo-huawei                 # only the Huawei columns
#   tools/collect_walk.sh --list                                                  # show the branches
#
# Secrets are never passed on the command line (they would show in `ps`): they are read from the
# environment (ZTW_COMMUNITY, ZTW_AUTH_PASS, ZTW_PRIV_PASS) or asked interactively, and written to a
# temporary snmp.conf (mode 600) that is deleted at the end. They never reach the output files.
# The output files are created anew, readable by your user only (an earlier <out>.walk/.meta is deleted);
# if one cannot be protected or written the run stops. Work in a new private folder (docs/LAB.md). A failed query is recorded in <out>.meta as a
# kind of error (timeout, authentication, other); the net-snmp message, which names the device, is
# shown on the terminal only.
#
# Output: <out>.walk (raw snmpbulkwalk output, numeric OIDs, strings in hex) and <out>.meta (what was
# collected, timings, errors; no secrets). Next steps, inside the network (docs/LAB.md):
#   python3 tools/summarize_walk.py <out>.walk > resumen.txt      # no device values
#   python3 tools/walk2snmprec.py <out>.walk > <out>.snmprec
#   python3 tools/anonymize_walk.py <out>.snmprec --map mapping.json -o <name>.snmprec
#       (with ZTW_COMMUNITY / ZTW_AUTH_PASS / ZTW_PRIV_PASS exported it also removes those secrets)
set -euo pipefail
umask 077  # everything written here holds real data of the network

# name | OID | why it is safe/useful
BRANCHES=(
  "system|1.3.6.1.2.1.1|SNMPv2-MIB system group (identity, fingerprint)"
  "interfaces|1.3.6.1.2.1.2|IF-MIB ifNumber + ifTable"
  "ifXTable|1.3.6.1.2.1.31.1.1|IF-MIB ifXTable (names, aliases, HC counters, speed)"
  "entPhysical|1.3.6.1.2.1.47.1.1.1|ENTITY-MIB entPhysicalTable (inventory)"
  "entSensor|1.3.6.1.2.1.99.1.1|ENTITY-SENSOR-MIB entPhySensorTable"
  "lldpLocal|1.0.8802.1.1.2.1.3|LLDP-MIB local system and ports"
  "lldpRemote|1.0.8802.1.1.2.1.4|LLDP-MIB remote systems and management addresses"
  "mplsLsr|1.3.6.1.2.1.10.166.2|MPLS-LSR-STD-MIB"
  "mplsTe|1.3.6.1.2.1.10.166.3|MPLS-TE-STD-MIB"
  "mplsLdp|1.3.6.1.2.1.10.166.4|MPLS-LDP-STD-MIB (entities, peers, sessions)"
  "mplsL3VpnConf|1.3.6.1.2.1.10.166.11.1.2|MPLS-L3VPN-STD-MIB VRF/interface config (NOT the route table)"
  "pw|1.3.6.1.2.1.10.246.1|PW-STD-MIB pseudowires"
  "ospfGeneral|1.3.6.1.2.1.14.1|OSPF-MIB general group"
  "ospfArea|1.3.6.1.2.1.14.2|OSPF-MIB areas"
  "ospfIf|1.3.6.1.2.1.14.7|OSPF-MIB interfaces"
  "ospfNbr|1.3.6.1.2.1.14.10|OSPF-MIB neighbours (NOT the LSDB)"
  "bgpVersion|1.3.6.1.2.1.15.1|BGP4-MIB bgpVersion"
  "bgpLocalAs|1.3.6.1.2.1.15.2|BGP4-MIB bgpLocalAs"
  "bgpPeers|1.3.6.1.2.1.15.3|BGP4-MIB bgpPeerTable (NOT bgp4PathAttrTable)"
  "bgpIdentifier|1.3.6.1.2.1.15.4|BGP4-MIB bgpIdentifier"
  "huaweiEntityState5|1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5|hwEntityStateTable column 5"
  "huaweiEntityState7|1.3.6.1.4.1.2011.5.25.31.1.1.1.1.7|hwEntityStateTable column 7"
  "huaweiEntityState11|1.3.6.1.4.1.2011.5.25.31.1.1.1.1.11|hwEntityStateTable column 11"
  "huaweiOptical5|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.5|hwOpticalModuleInfoTable column 5"
  "huaweiOptical7|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.7|hwOpticalModuleInfoTable column 7"
  "huaweiOptical8|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.8|hwOpticalModuleInfoTable column 8"
  "huaweiOptical9|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.9|hwOpticalModuleInfoTable column 9"
  "huaweiOptical13|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.13|hwOpticalModuleInfoTable column 13"
  "huaweiOptical14|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.14|hwOpticalModuleInfoTable column 14"
  "huaweiOptical15|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.15|hwOpticalModuleInfoTable column 15"
  "huaweiOptical16|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.16|hwOpticalModuleInfoTable column 16"
  "huaweiOptical20|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.20|hwOpticalModuleInfoTable column 20"
  "huaweiOptical21|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.21|hwOpticalModuleInfoTable column 21"
  "huaweiOptical22|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.22|hwOpticalModuleInfoTable column 22"
  "huaweiOptical23|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.23|hwOpticalModuleInfoTable column 23"
  "huaweiOptical24|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.24|hwOpticalModuleInfoTable column 24"
  "huaweiOptical25|1.3.6.1.4.1.2011.5.25.31.1.1.3.1.25|hwOpticalModuleInfoTable column 25"
  # only the columns the profile reads: the rest of these tables may name customers
  "huaweiFan6|1.3.6.1.4.1.2011.5.25.31.1.1.10.1.6|hwFanStatusTable column 6"
  "huaweiFan7|1.3.6.1.4.1.2011.5.25.31.1.1.10.1.7|hwFanStatusTable column 7"
  "huaweiFan8|1.3.6.1.4.1.2011.5.25.31.1.1.10.1.8|hwFanStatusTable column 8"
  "huaweiFan9|1.3.6.1.4.1.2011.5.25.31.1.1.10.1.9|hwFanStatusTable column 9"
  "huaweiPower5|1.3.6.1.4.1.2011.5.25.31.1.1.18.1.5|hwPwrStatusTable column 5"
  "huaweiPower6|1.3.6.1.4.1.2011.5.25.31.1.1.18.1.6|hwPwrStatusTable column 6"
  "huaweiPower9|1.3.6.1.4.1.2011.5.25.31.1.1.18.1.9|hwPwrStatusTable column 9"
  "huaweiAlarm2|1.3.6.1.4.1.2011.5.25.180.1.8.1.2|hwAlarmActiveTable column 2"
  "huaweiAlarm3|1.3.6.1.4.1.2011.5.25.180.1.8.1.3|hwAlarmActiveTable column 3"
  "huaweiBgpAf2|1.3.6.1.4.1.2011.5.25.177.1.1.1.1.2|hwBgpPeerAddrFamilyTable column 2"
  "huaweiBgpAf3|1.3.6.1.4.1.2011.5.25.177.1.1.1.1.3|hwBgpPeerAddrFamilyTable column 3"
  "huaweiBgpAf4|1.3.6.1.4.1.2011.5.25.177.1.1.1.1.4|hwBgpPeerAddrFamilyTable column 4"
  "huaweiBgpAf6|1.3.6.1.4.1.2011.5.25.177.1.1.1.1.6|hwBgpPeerAddrFamilyTable column 6"
  "huaweiPw1|1.3.6.1.4.1.2011.5.25.119.4.1.1.1.1.1|hwPWVcTable column 1"
  "huaweiPw5|1.3.6.1.4.1.2011.5.25.119.4.1.1.1.1.5|hwPWVcTable column 5"
  "huaweiPw6|1.3.6.1.4.1.2011.5.25.119.4.1.1.1.1.6|hwPWVcTable column 6"
  "huaweiPw7|1.3.6.1.4.1.2011.5.25.119.4.1.1.1.1.7|hwPWVcTable column 7"
  "raisecomRosVersion|1.3.6.1.4.1.8886.60.131.1.1|ROSMGMT-VERSION-MIB scalars (profile probe)"
)

HOST="" OUT="" VERSION="2c" USER_NAME="" LEVEL="authPriv" AUTH="SHA-256" PRIV="AES-128" CONTEXT=""
TIMEOUT=5 RETRIES=1 BRANCH_LIMIT=300 PAUSE=2 MAXREP=10
EXTRA=()
ONLY_HUAWEI=0 LIST=0

usage() { sed -n '2,33p' "$0"; exit "${1:-0}"; }
die() { echo "ERROR: $*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    -v|--version) VERSION="${2#v}"; shift 2 ;;
    --user) USER_NAME="$2"; shift 2 ;;
    --level) LEVEL="$2"; shift 2 ;;
    --auth) AUTH="$2"; shift 2 ;;
    --priv) PRIV="$2"; shift 2 ;;
    --context) CONTEXT="$2"; shift 2 ;;
    --timeout) TIMEOUT="$2"; shift 2 ;;
    --retries) RETRIES="$2"; shift 2 ;;
    --branch-limit) BRANCH_LIMIT="$2"; shift 2 ;;
    --pause) PAUSE="$2"; shift 2 ;;
    --max-repetitions) MAXREP="$2"; shift 2 ;;
    --extra) EXTRA+=("extra|$2|added with --extra"); shift 2 ;;
    --solo-huawei) ONLY_HUAWEI=1; shift ;;
    --list) LIST=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "unknown option: $1" >&2; usage 2 ;;
  esac
done

if [[ $ONLY_HUAWEI -eq 1 ]]; then
  [[ ${#EXTRA[@]} -eq 0 ]] || die "--solo-huawei cannot be combined with --extra"
  mapfile -t BRANCHES < <(printf '%s\n' "${BRANCHES[@]}" | grep '^huawei')
fi
if [[ $LIST -eq 1 ]]; then
  for b in "${BRANCHES[@]}"; do IFS='|' read -r n o w <<<"$b"; printf '%-20s %-32s %s\n' "$n" "$o" "$w"; done
  exit 0
fi

[[ -n "$HOST" && -n "$OUT" ]] || usage 2
command -v snmpbulkwalk >/dev/null || die "snmpbulkwalk not found: install net-snmp client tools (snmp)"
command -v timeout >/dev/null || die "coreutils 'timeout' not found"
[[ "$VERSION" == "2c" || "$VERSION" == "3" ]] || die "version must be 2c or 3"
for n in "$TIMEOUT" "$RETRIES" "$BRANCH_LIMIT" "$PAUSE" "$MAXREP"; do
  [[ "$n" =~ ^[0-9]+$ ]] || die "numeric options must be integers"
done
[[ "$BRANCH_LIMIT" =~ [1-9] ]] || die "--branch-limit must be above 0 (0 would remove the time limit)"
# these are copied to the .meta: only the known words (the rejected text is not repeated)
[[ "$LEVEL" =~ ^(noAuthNoPriv|authNoPriv|authPriv)$ ]] || die "--level: noAuthNoPriv, authNoPriv or authPriv"
[[ "$AUTH" =~ ^(MD5|SHA(-?(1|224|256|384|512))?)$ ]] || die "--auth: MD5, SHA, SHA-224, SHA-256, SHA-384 or SHA-512"
[[ "$PRIV" =~ ^(DES|AES(-?(128|192|256))?)$ ]] || die "--priv: DES, AES, AES-128, AES-192 or AES-256"
for b in "${EXTRA[@]}"; do
  IFS='|' read -r _ oid _ <<<"$b"
  [[ "$oid" =~ ^[0-9]+(\.[0-9]+)+$ ]] || die "--extra needs a numeric OID: $oid"
  case "$oid" in 1.3.6.1.2.1.15.6*|1.3.6.1.2.1.15.5*|1.3.6.1.2.1.4.21*|1.3.6.1.2.1.4.24*|1.3.6.1.2.1.14.4*|1.3.6.1.2.1.10.166.11.1.4*)
    die "--extra $oid is a routing/path table: not allowed (size and load on the device)" ;;
  esac
done

ask() {  # ask <var> <prompt>: from environment or silent prompt
  local var="$1" prompt="$2"
  if [[ -z "${!var:-}" ]]; then
    [[ -t 0 ]] || die "$var is not set and there is no terminal to ask for it"
    read -r -s -p "$prompt: " "${var?}"; echo >&2
  fi
  [[ -n "${!var}" ]] || die "$var is empty"
}

CONF_DIR="$(mktemp -d)"
trap 'rm -rf -- "$CONF_DIR"' EXIT
chmod 700 "$CONF_DIR"
{
  if [[ "$VERSION" == "2c" ]]; then
    ask ZTW_COMMUNITY "Comunidad SNMP v2c"
    echo "defVersion 2c"
    echo "defCommunity $ZTW_COMMUNITY"
  else
    [[ -n "$USER_NAME" ]] || die "--user is required for v3"
    echo "defVersion 3"
    echo "defSecurityName $USER_NAME"
    echo "defSecurityLevel $LEVEL"
    if [[ "$LEVEL" != "noAuthNoPriv" ]]; then
      ask ZTW_AUTH_PASS "Clave de autenticación v3"
      echo "defAuthType $AUTH"
      echo "defAuthPassphrase $ZTW_AUTH_PASS"
    fi
    if [[ "$LEVEL" == "authPriv" ]]; then
      ask ZTW_PRIV_PASS "Clave de privacidad v3"
      echo "defPrivType $PRIV"
      echo "defPrivPassphrase $ZTW_PRIV_PASS"
    fi
    [[ -n "$CONTEXT" ]] && echo "defContext $CONTEXT"
  fi
} > "$CONF_DIR/snmp.conf"
chmod 600 "$CONF_DIR/snmp.conf"

export SNMPCONFPATH="$CONF_DIR" SNMP_PERSISTENT_DIR="$CONF_DIR" MIBS=""
WALK="$OUT.walk" META="$OUT.meta"
# never write through what is already there (a file of an earlier run, a link): remove and create
rm -f -- "$META" "$WALK" || die "no se pudo reemplazar $WALK o $META"
for f in "$WALK" "$META"; do
  (set -C; : > "$f") || die "no se pudo crear $f"
  [[ "$(stat -c %a -- "$f")" == 600 ]] || die "no se pudo proteger $f: use una carpeta propia (docs/LAB.md)"
done
# a random mark in both files: the summary only trusts a .meta of the same run
CAPTURE="$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
echo "# captura $CAPTURE" >> "$WALK" || die "no se pudo escribir $WALK"
NETSNMP="$(snmpbulkwalk --version 2>&1 | grep -m1 -o -E '^NET-SNMP version: [0-9][0-9A-Za-z.]*' || true)"
{
  echo "# zt-nms collect_walk $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "# captura $CAPTURE"
  echo "# ${NETSNMP:-net-snmp: version desconocida}"
  echo "# snmp version $VERSION$( [[ "$VERSION" == 3 ]] && echo " level $LEVEL auth $AUTH priv $PRIV" )"
  echo "# timeout ${TIMEOUT}s retries $RETRIES branch-limit ${BRANCH_LIMIT}s pause ${PAUSE}s max-repetitions $MAXREP"
  echo "# consultas $(( ${#BRANCHES[@]} + ${#EXTRA[@]} ))"
  # the plan: each query once; the summary compares it with the records and the walk
  for b in "${BRANCHES[@]}" "${EXTRA[@]}"; do IFS='|' read -r _ planned _ <<<"$b"; echo "# plan $planned"; done
  echo "# branch | oid | lines | seconds | status"
} > "$META"

total=0
for b in "${BRANCHES[@]}" "${EXTRA[@]}"; do
  IFS='|' read -r name oid _why <<<"$b"
  start=$(date +%s)
  tmp="$CONF_DIR/branch.out" err="$CONF_DIR/branch.err" kept="$CONF_DIR/branch.kept"
  status=ok
  # fresh work files: a leftover of the previous branch must never be taken for this one
  rm -f -- "$tmp" "$err" "$kept" || die "no se pudo preparar el temporal: captura incompleta"
  { : > "$tmp" && : > "$err" && : > "$kept"; } || die "no se pudo crear el temporal: captura incompleta"
  # -On numeric OIDs, -Ox strings as hex (lossless), -Oe numeric enums, -Ot raw timeticks, -OU no units,
  # -Cc tolerate non-increasing OIDs (buggy agents), -Cr max-repetitions per GETBULK.
  # Through cat: net-snmp does not report a full disk, cat does.
  set +e
  timeout "$BRANCH_LIMIT" snmpbulkwalk -On -Ox -Oe -Ot -OU -Cc "-Cr$MAXREP" -t "$TIMEOUT" -r "$RETRIES" \
    "$HOST" "$oid" 2> "$err" | cat > "$tmp"
  codes=("${PIPESTATUS[@]}")
  set -e
  rc=${codes[0]}
  [[ ${codes[1]} -eq 0 ]] || die "no se pudo guardar la respuesta: captura incompleta"
  if [[ $rc -eq 124 ]]; then
    status="time-limit (partial data kept)"
  elif [[ $rc -ne 0 ]]; then
    # the net-snmp message names the device: only its kind is written to the file
    if grep -q -i 'timeout' "$CONF_DIR/branch.err"; then
      status="error: timeout"
    elif grep -q -i -E 'authentication|unknown user|decryption|security level' "$CONF_DIR/branch.err"; then
      status="error: authentication"
    else
      status="error: rc=$rc"
    fi
    # the message names the device: to a terminal only, never into a redirected log
    if [[ -t 2 ]]; then
      echo "  detalle (solo en pantalla): $(head -c 200 "$err" | tr '\n' ' ')" >&2
    fi
  fi
  # Absent branches answer "No Such Object/Instance": not an error, just nothing to keep.
  # grep: 1 means "nothing to keep"; anything above is a failure to read or write
  grep_rc=0
  grep -v -E ' = No (Such (Object|Instance)|more variables)' "$tmp" > "$kept" || grep_rc=$?
  [[ $grep_rc -le 1 ]] || die "no se pudo filtrar la respuesta: captura incompleta"
  # a marker per branch: the summary reads each one on its own (comments are ignored by the tools)
  echo "# rama $oid" >> "$WALK" || die "no se pudo escribir $WALK: captura incompleta"
  cat -- "$kept" >> "$WALK" || die "no se pudo escribir $WALK: captura incompleta"
  lines=$(grep -c -E '^\.' "$kept" || [[ $? -eq 1 ]]) || die "no se pudo leer la respuesta: captura incompleta"
  # "absent" only when the query itself went well: an error or a cut says nothing about the device
  if [[ "$status" == ok && "$lines" -eq 0 ]]; then
    status=absent
  fi
  secs=$(( $(date +%s) - start ))
  total=$((total + lines))
  printf '%-20s %-32s %6s lines %4ss  %s\n' "$name" "$oid" "$lines" "$secs" "$status" | tee -a "$META" >&2
  sleep "$PAUSE"
done
# the walk is final: its digest goes in the .meta, so a row that is edited, moved or cut afterwards
# no longer matches (the summary compares it)
DIGEST="$(sha256sum -- "$WALK" | cut -d' ' -f1)"
[[ "$DIGEST" =~ ^[0-9a-f]{64}$ ]] || die "no se pudo calcular la huella de $WALK: captura incompleta"
echo "# sha256 $DIGEST" >> "$META" || die "no se pudo escribir $META"
echo "# total lines: $total" >> "$META"
echo "Listo: $WALK ($total OIDs) y $META. Resumen sin valores: python3 tools/summarize_walk.py $WALK" >&2
echo "AVISO: $WALK y $META tienen datos reales. Son solo para uso dentro de su red: no los comparta (tampoco anonimizados)." >&2
