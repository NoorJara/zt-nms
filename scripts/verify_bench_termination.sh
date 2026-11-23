#!/usr/bin/env bash
# Verifies what the benchmark harness does when it receives SIGTERM, to explain exit code 143.
# The harness maps SIGTERM to SIGINT: it must clean up, write its exit file and exit 130 — never
# 143. A process that dies of an unhandled SIGTERM is reported as 143 by the shell, so a 143 seen
# in a run is the signalled WRAPPER, not a harness crash. Uses the live lab (8 nodes, 3 cycles).
#   scripts/verify_bench_termination.sh <work_dir>
set -uo pipefail
cd "$(dirname "$0")/.."
W="${1:?work dir}"; mkdir -p "$W"; rm -f "$W"/*
.venv/bin/python -u scripts/bench_poller.py --nodes 8 --live-lab --items 16 --interval 60 \
  --cycles 3 --out "$W/run.md" --exit-file "$W/run.exit" >"$W/run.log" 2>&1 &
PID=$!
for _ in $(seq 1 120); do grep -q "PREFLIGHT" "$W/run.log" 2>/dev/null && break; sleep 1; done
sleep 20   # inside the measurement window
echo "sending SIGTERM to harness pid $PID at $(date -u +%T)" | tee "$W/events.txt"
kill -TERM "$PID"
for _ in $(seq 1 40); do kill -0 "$PID" 2>/dev/null || break; sleep 1; done
if kill -0 "$PID" 2>/dev/null; then
  echo "harness still running 40 s after SIGTERM (the signal did not stop it)" | tee -a "$W/events.txt"
  kill -INT "$PID"; echo "sent SIGINT" | tee -a "$W/events.txt"
fi
wait "$PID"; CODE=$?
echo "harness exit code: $CODE" | tee -a "$W/events.txt"
echo "exit file: $(cat "$W/run.exit" 2>/dev/null || echo missing)" | tee -a "$W/events.txt"
echo "CLEANUP line: $(grep -c 'CLEANUP complete' "$W/run.log")" | tee -a "$W/events.txt"
echo "scratch databases left: $(docker exec zt-db psql -U ztnms -d postgres -Atc "select count(*) from pg_database where datname like 'ztnms_bench_%'")" | tee -a "$W/events.txt"
echo "bench containers left: $(docker ps -a --format '{{.Names}}' | grep -c '^zt-ztnms-bench')" | tee -a "$W/events.txt"
# the control: a wrapper that is itself signalled reports 143
bash -c 'sleep 30 & wait' & WP=$!; sleep 1; kill -TERM $WP; wait $WP; echo "signalled wrapper exit code: $?" | tee -a "$W/events.txt"
