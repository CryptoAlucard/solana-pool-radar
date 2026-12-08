#!/usr/bin/env bash
# Keep Solana Pool Radar running: restart it if it exits, and kill + restart it
# when the collector heartbeat goes stale (stuck request, wedged thread).
#
#   scripts/supervise_radar.sh            # run in the foreground
#   setsid nohup scripts/supervise_radar.sh >/dev/null 2>&1 &   # run detached
#
# Env: RADAR_STALE_SECONDS (default 240), RADAR_CHECK_SECONDS (default 20)
set -u
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PY="$ROOT/.venv/bin/python"
LOG="$ROOT/radar_run.log"
HEARTBEAT="$ROOT/data/heartbeat"
SUP_PID_FILE="$ROOT/data/supervisor.pid"
CHILD_PID_FILE="$ROOT/radar.pid"
STALE="${RADAR_STALE_SECONDS:-240}"
CHECK="${RADAR_CHECK_SECONDS:-20}"

mkdir -p "$ROOT/data"
if [ -f "$SUP_PID_FILE" ] && kill -0 "$(cat "$SUP_PID_FILE")" 2>/dev/null; then
  echo "supervisor already running (pid $(cat "$SUP_PID_FILE"))" >&2
  exit 1
fi
echo $$ > "$SUP_PID_FILE"

child=""
stop=0
trap 'stop=1; [ -n "$child" ] && kill "$child" 2>/dev/null' TERM INT

note() { echo "$(date '+%Y-%m-%d %H:%M:%S') SUPERVISOR: $*" >> "$LOG"; }

note "supervisor started pid $$ (stale=${STALE}s)"
backoff=5
while [ "$stop" -eq 0 ]; do
  rm -f "$HEARTBEAT"
  "$PY" -m radar >> "$LOG" 2>&1 &
  child=$!
  echo "$child" > "$CHILD_PID_FILE"
  started=$(date +%s)
  note "radar started pid $child"

  while [ "$stop" -eq 0 ] && kill -0 "$child" 2>/dev/null; do
    sleep "$CHECK" &
    wait $!
    now=$(date +%s)
    if [ -f "$HEARTBEAT" ]; then
      hb=$(cut -d' ' -f1 "$HEARTBEAT" 2>/dev/null || echo 0)
    else
      hb=$started
    fi
    age=$(( now - ${hb%.*} ))
    if [ "$age" -gt "$STALE" ]; then
      note "heartbeat stale for ${age}s; killing radar pid $child"
      kill "$child" 2>/dev/null
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$child" 2>/dev/null || break
        sleep 1
      done
      kill -9 "$child" 2>/dev/null
      break
    fi
  done

  wait "$child" 2>/dev/null
  code=$?
  [ "$stop" -eq 1 ] && break
  ran=$(( $(date +%s) - started ))
  note "radar pid $child exited (code $code) after ${ran}s; restarting in ${backoff}s"
  if [ "$ran" -gt 600 ]; then backoff=5; else backoff=$(( backoff * 2 > 120 ? 120 : backoff * 2 )); fi
  sleep "$backoff" &
  wait $!
done
note "supervisor stopping"
rm -f "$SUP_PID_FILE"
