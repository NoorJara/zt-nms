#!/usr/bin/env bash
# Pre-update check, end to end in the isolated Docker-in-Docker server (REAL stack, REAL installer):
#
#   scripts/test_preflight_upgrade.sh loss|enforce|expired|compatible <old bundle> <new bundle> [--keep]
#
# Every run writes into its OWN directory: $ZTNMS_PREFLIGHT_OUT/<new version>/<scenario>-<UTC stamp>/
# (earlier runs are never touched or reused) and an rc-ledger.txt with the exit code of each step.
#
# loss        OLD predates the identity rules (use 0.18.0, which ALREADY has host keys, enforce and the
#             dated «report» transition). Seeds every case and checks the preflight against what the
#             OLD code itself decides (ssh_hostkeys.load_check run inside the old container):
#               ATN-01 verified key                         -> works before and after (no finding)
#               ATN-02 no key, «report» transition active   -> LOSS (worked only through the transition)
#               ATN-03 Telnet, no consent requirement then  -> LOSS
#               ATN-04 own SNMP profile not marked for traps-> LOSS (any flagged community was accepted)
#               ATN-05 no key, created after the transition -> already blocked by enforce (not a loss)
#               ATN-06 verified key + a different key seen  -> changed: already stopped (not a loss)
#             The update must stop (exit 20) with .env, VERSION, the database and the stack untouched;
#             only --ack-impact with the exact report id lets it continue.
# enforce     OLD = 0.18.0 with NO transition ever enabled: every node without a key was already blocked.
# expired     OLD = 0.18.0 with a transition that ended yesterday: already blocked too.
#             Both must update without asking for anything; the old pending items stay visible.
# compatible  OLD already enforces everything (use 0.21.3) and every access is verified or was already
#             pending: the update must go through without asking for anything, and the old pending
#             items stay visible.
# Synthetic rows only (198.18.0.0/15); the secrets stored are placeholders.
set -euo pipefail
source "$(dirname "$0")/testenv.sh"

SCENARIO="${1:?usage: test_preflight_upgrade.sh <loss|compatible> <old bundle> <new bundle> [--keep]}"
OLD="${2:?old bundle}"
NEW="${3:?new bundle}"
KEEP="${4:-}"
BASE="${ZTNMS_PREFLIGHT_OUT:-$(mktemp -d)}"
OUT="$BASE/$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')/$SCENARIO-$(date -u +%Y%m%dT%H%M%SZ)"
[[ ! -e "$OUT" ]] || { echo "$OUT already exists: runs are never reused" >&2; exit 2; }
mkdir -p "$OUT"
LEDGER="$OUT/rc-ledger.txt"
note_rc() { printf '%s  %-34s rc=%s\n' "$(date -u +%H:%M:%S)" "$1" "$2" >> "$LEDGER"; }
[[ "$KEEP" == "--keep" ]] || trap testenv_cleanup EXIT

in_server() { docker exec "$TEST_CONTAINER" "$@"; }
psql_db() { docker exec -i "$TEST_CONTAINER" docker exec -i zt-db psql -U ztnms -d ztnms -v ON_ERROR_STOP=1 -Atq "$@"; }
fingerprint() { # everything that must NOT change while the update is stopped
  {
    in_server sha256sum /opt/zt-nms/.env
    in_server cat /opt/zt-nms/VERSION
    psql_db -c "select version_num from alembic_version order by 1"
    psql_db -c "select count(*) from node"
    in_server docker inspect zt-api zt-poller zt-trapd --format '{{.Name}} {{.Image}}'
  } | sha256sum | cut -d' ' -f1
}
installer() { # run the NEW installer, keep the output, return its exit code
  local rc=0 log="$1"
  shift
  testenv_install "$NEW" "$@" >"$log" 2>&1 || rc=$?
  note_rc "installer $(basename "$log") ($*)" "$rc"
  return "$rc"
}

testenv_start
rc=0
out="$(testenv_install "$OLD" --web-port "$TEST_WEB_PORT")" || rc=$?
[[ $rc -eq 0 ]] || { printf '%s\n' "$out" | sed '/^Contraseña temporal:/d'; exit "$rc"; }
testenv_wait_ready
log "seeding synthetic nodes on $(basename "$OLD") ($SCENARIO)"
if [[ "$SCENARIO" == loss ]]; then
psql_db <<'SQL'
insert into site (name) values ('s-lab');
insert into cli_credential (name, username, secret_enc) values ('lab-cli', 'u', '\x00');
insert into cli_credential_link (scope, scope_id, credential_id) select 'default', 0, id from cli_credential;
insert into snmp_credential (name, version, secret_enc, use_for_traps) values
  ('lab-shared', 'v2c', '\x00', true), ('lab-own', 'v2c', '\x00', false);
insert into app_setting (key, value, description)
  select 'snmp.default_credential_id', to_jsonb(id), 'default' from snmp_credential where name = 'lab-shared';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.1'::inet, 'acsr', 'ssh',    'ATN-01' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.2'::inet, 'acsr', 'ssh',    'ATN-02' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.3'::inet, 'acsr', 'telnet', 'ATN-03' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name, snmp_credential_id)
  select s.id, '198.18.0.4'::inet, 'acsr', 'ssh', 'ATN-04', c.id from site s, snmp_credential c where s.name = 's-lab' and c.name = 'lab-own';
-- the transition covers the four nodes that exist now and ends in the future
insert into app_setting (key, value, description) values
  ('ssh.hostkey_report_until', to_jsonb((current_date + 30)::text), 'transition'),
  ('ssh.hostkey_report_max_node', to_jsonb((select max(id) from node)), 'transition');
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.5'::inet, 'acsr', 'ssh', 'ATN-05' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.6'::inet, 'acsr', 'ssh', 'ATN-06' from site where name = 's-lab';
insert into ssh_host_key (node_id, port, fingerprint, state, source)
  select id, 22, 'SHA256:lab-' || id, 'trusted', 'approved' from node where mgmt_ip in ('198.18.0.1', '198.18.0.4', '198.18.0.6');
insert into ssh_host_key (node_id, port, fingerprint, state, source)
  select id, 22, 'SHA256:otra-' || id, 'pending', 'observed' from node where mgmt_ip = '198.18.0.6';
SQL
else
psql_db <<'SQL'
insert into site (name) values ('s-lab');
insert into cli_credential (name, username, secret_enc) values ('lab-cli', 'u', '\x00');
insert into cli_credential_link (scope, scope_id, credential_id) select 'default', 0, id from cli_credential;
insert into snmp_credential (name, version, secret_enc, use_for_traps) values ('lab-shared', 'v2c', '\x00', true);
insert into app_setting (key, value, description)
  select 'snmp.default_credential_id', to_jsonb(id), 'default' from snmp_credential;
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.1'::inet, 'acsr', 'ssh', 'ATN-01' from site where name = 's-lab';
insert into node (site_id, mgmt_ip, role, cli_method, sys_name) select id, '198.18.0.2'::inet, 'acsr', 'ssh', 'ATN-02' from site where name = 's-lab';
insert into ssh_host_key (node_id, port, fingerprint, state, source)
  select id, 22, 'SHA256:lab-' || id, 'trusted', 'approved' from node where mgmt_ip = '198.18.0.1';
SQL
  if [[ "$SCENARIO" == expired ]]; then
    psql_db <<'SQL'
insert into app_setting (key, value, description) values
  ('ssh.hostkey_report_until', to_jsonb((current_date - 1)::text), 'transition ended yesterday'),
  ('ssh.hostkey_report_max_node', to_jsonb((select max(id) from node)), 'transition');
SQL
  fi
fi

before="$(fingerprint)"
log "state before the update: $before"

old_verdicts() { # what the OLD code itself decides for each SSH node: ssh_hostkeys.load_check
  docker exec -i "$TEST_CONTAINER" docker exec -i zt-api python - <<'PY'
import asyncio, json
from sqlalchemy import select
from ztnms.core import ssh_hostkeys as h
from ztnms.core.config import get_settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Node

async def main():
    engine = create_engine(get_settings())
    out = {}
    async with create_session_factory(engine)() as db:
        for n in (await db.execute(select(Node).order_by(Node.id))).scalars():
            c = await h.load_check(db, n)
            out[str(n.mgmt_ip)] = bool(c.trusted.get(22)) or bool(getattr(c, "report", False))  # connects without asking an admin
    await engine.dispose()
    print(json.dumps(out))
asyncio.run(main())
PY
}
old_verdicts | tail -1 | tee "$OUT/old-code-verdicts.json"

if [[ "$SCENARIO" == loss ]]; then
  log "1. update without acceptance: must stop with 20 and change nothing"
  rc=0; installer "$OUT/update-1.log" --web-port "$TEST_WEB_PORT" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 20 ]] || { cat "$OUT/update-1.log"; echo "expected 20" >&2; exit 1; }
  [[ "$(fingerprint)" == "$before" ]] || { echo "the stopped update changed the installation" >&2; exit 1; }
  grep -q "ATN-02" "$OUT/update-1.log" || { echo "the report does not name the node" >&2; exit 1; }

  log "2. --preflight (text and JSON): changes nothing, same report twice, no secrets"
  rc=0; installer "$OUT/preflight.txt" --preflight || rc=$?
  [[ $rc -eq 20 ]] || { echo "preflight exit $rc, expected 20" >&2; exit 1; }
  rc=0; installer "$OUT/preflight-a.json" --preflight --format json || rc=$?
  rc=0; installer "$OUT/preflight-b.json" --preflight --format json || rc=$?
  python3 - "$OUT/preflight-a.json" "$OUT/preflight-b.json" "$OUT/old-code-verdicts.json" <<'PY'
import json, re, sys
def body(p):
    t = open(p).read()
    return json.loads(t[t.index("{"):t.rindex("}") + 1])
a, b = body(sys.argv[1]), body(sys.argv[2])
assert a == b, "the report is not idempotent"
text = json.dumps(a).lower()
for word in ("password", "community", "secret", "private"):
    assert word not in text, f"the JSON mentions {word}"
loss = {(f["purpose"], f["node"].split()[0], f["target"]) for f in a["findings"] if f["severity"] == "loss"}
print(sorted(loss))
existing = {(f["node"].split()[0], f["before_reason"]) for f in a["findings"] if f["severity"] == "existing"}
assert existing == {("ATN-05", "transition_not_covered"), ("ATN-06", "changed")}, existing
assert not any(f["node"].startswith("ATN-01") for f in a["findings"]), "a verified key must not appear"
assert loss == {("ssh", "ATN-02", "198.18.0.2:22"), ("telnet", "ATN-03", "198.18.0.3:23"),
                ("trap", "ATN-04", "trap v2c desde 198.18.0.4")}, loss
open(sys.argv[1] + ".id", "w").write(a["report_id"])
old = json.load(open(sys.argv[3]))
for d in a["destinations"]:
    if d["purpose"] != "ssh" or d["before_reason"] in ("changed", "revoked"):
        continue
    ip = d["target"].split(":")[0]
    assert d["before"] == old[ip], f"{ip}: preflight says before={d['before']}, the old code says {old[ip]}"
print("preflight 'before' agrees with the old code for every SSH node it evaluates")
PY
  rid="$(cat "$OUT/preflight-a.json.id")"
  [[ "$(fingerprint)" == "$before" ]] || { echo "--preflight changed the installation" >&2; exit 1; }

  log "3. acceptance of another report id is rejected (21) and nothing changes"
  rc=0; installer "$OUT/update-bad-ack.log" --web-port "$TEST_WEB_PORT" --ack-impact 0000000000000000 || rc=$?
  [[ $rc -eq 21 ]] || { cat "$OUT/update-bad-ack.log"; echo "expected 21, got $rc" >&2; exit 1; }
  [[ "$(fingerprint)" == "$before" ]] || { echo "a rejected acceptance changed the installation" >&2; exit 1; }

  keys_before="$(psql_db -c "select node_id, port, fingerprint, state from ssh_host_key order by 1, 2, 3, 4")"
  echo "$keys_before" > "$OUT/ssh-keys-before.txt"

  log "4. acceptance of the exact report: the update proceeds (non-interactive)"
  rc=0; installer "$OUT/update-2.log" --web-port "$TEST_WEB_PORT" --ack-impact "$rid" || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 0 ]] || { tail -40 "$OUT/update-2.log"; exit 1; }
  testenv_wait_ready
  in_server sh -c "cat /opt/zt-nms/VERSION" | grep -q "$(basename "$NEW" -offline.tar.gz | sed 's/^zt-nms-//')"
  in_server sh -c "ls -l /opt/zt-nms/preflight/ack-$rid.json /opt/zt-nms/preflight/report-$rid.json" | tee "$OUT/files.txt"
  in_server cat "/opt/zt-nms/preflight/ack-$rid.json" | tee "$OUT/ack.json"
  grep -q '"grants_access": false' "$OUT/ack.json"
  grep -q "Pérdidas previstas" "$OUT/update-2.log" || { echo "no after-update comparison" >&2; exit 1; }
  ! grep -q "Pérdidas inesperadas.*: [1-9]" "$OUT/update-2.log" || { echo "unexpected loss" >&2; exit 1; }
  # every accepted loss must come back as foreseen: the same set, not just «some» (a lost ATN-04 passed once)
  python3 - "$OUT/ack.json" "$OUT/update-2.log" <<'PY'
import json, re, sys
covers = sorted((c["purpose"], c["node_id"], c["target"]) for c in json.load(open(sys.argv[1]))["covers"])
text = open(sys.argv[2]).read()
block = text[text.index("Pérdidas previstas"):text.index("Pérdidas inesperadas")]
shown = sorted((p, int(n), t.strip()) for p, n, t in re.findall(r"- (\w+) · nodo (\d+) · (\S.*)", block))
assert shown == covers, f"accepted {covers} but the comparison shows {shown}"  # same nodes, same multiplicity
print("foreseen losses shown == accepted losses (node, purpose, target):", shown)
PY

  log "5. what was lost was not restored by the update (the lost access is still pending)"
  [[ "$(psql_db -c "select count(*) from node_cli_consent where kind='telnet' and binding is not null")" == 0 ]]
  # the verified identities are exactly the same rows (node, port, fingerprint, state), none added or lost
  [[ "$(psql_db -c "select node_id, port, fingerprint, state from ssh_host_key order by 1, 2, 3, 4")" == "$keys_before" ]] \
    || { echo "the set of SSH identities changed during the update" >&2; exit 1; }

  log "6. --recheck after the fact: confirmed loss, exit 50, nothing reinstalled"
  rc=0; installer "$OUT/recheck.log" --recheck || rc=$?
  echo "   exit code: $rc"; [[ $rc -eq 50 ]] || { cat "$OUT/recheck.log"; exit 1; }
  rc=0; installer "$OUT/recheck.json" --recheck --format json || rc=$?
  [[ $rc -eq 50 ]] || { cat "$OUT/recheck.json"; echo "expected 50 from the JSON recheck" >&2; exit 1; }
  python3 - "$OUT/recheck.json" "$OUT/ack.json" <<'PY'
import json, sys
t = open(sys.argv[1]).read()
r = json.loads(t[t.index("\n{") + 1:t.rindex("}") + 1])
covers = sorted((c["purpose"], c["node_id"], c["target"]) for c in json.load(open(sys.argv[2]))["covers"])
foreseen = sorted((i["purpose"], i["node_id"], i["target"]) for i in r["foreseen"])
assert foreseen == covers, (foreseen, covers)  # node identity and multiplicity included
assert r["unexpected"] == [], r["unexpected"]
trap = r["coverage"]["trap"]
assert trap == {"operative": 5, "total": 6}, trap  # six nodes with trap rules before, ATN-04 lost: 5/6, never 5/5
print("recheck: foreseen == accepted; trap coverage", trap)
PY
else
  log "update with only pre-existing pending items ($SCENARIO): no acceptance asked"
  rc=0; installer "$OUT/preflight.txt" --preflight || rc=$?
  echo "   --preflight exit code: $rc"; [[ $rc -eq 0 ]] || { cat "$OUT/preflight.txt"; exit 1; }
  rc=0; installer "$OUT/preflight.json" --preflight --format json || rc=$?
  python3 - "$OUT/preflight.json" "$OUT/old-code-verdicts.json" <<'PY'
import json, sys
t = open(sys.argv[1]).read()
a = json.loads(t[t.index("{"):t.rindex("}") + 1])
old = json.load(open(sys.argv[2]))
assert a["totals"]["loss"] == 0 and a["totals"]["risk"] == 0, a["totals"]
for d in a["destinations"]:
    if d["purpose"] == "ssh":
        ip = d["target"].split(":")[0]
        assert d["before"] == old[ip], f"{ip}: preflight before={d['before']}, old code says {old[ip]}"
print("agrees with the old code; pending-before and pending-after is not a loss:",
      sorted((f["node"].split()[0], f["before_reason"]) for f in a["findings"]))
PY
  [[ "$(fingerprint)" == "$before" ]] || { echo "--preflight changed the installation" >&2; exit 1; }
  rc=0; installer "$OUT/update.log" --web-port "$TEST_WEB_PORT" || rc=$?
  echo "   update exit code: $rc"; [[ $rc -eq 0 ]] || { tail -40 "$OUT/update.log"; exit 1; }
  testenv_wait_ready
  grep -q "Comparando lo previsto" "$OUT/update.log"
  grep -q "YA PENDIENTE" "$OUT/preflight.txt" || { echo "the old pending item is not shown" >&2; exit 1; }
  log "healthy containers AND coverage reported separately"
  grep -E "Cobertura de monitoreo" "$OUT/update.log"
fi
note_rc "test process" 0
log "PASS ($SCENARIO): outputs in $OUT"
