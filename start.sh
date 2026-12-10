#!/usr/bin/env bash
# Voiceloom launcher for macOS (FR-19): checks prerequisites, sets up the venv, rebuilds the UI when it is
# stale, starts the API and the worker, waits for /api/health, opens the browser and stops both on Ctrl+C.
# A second run while Voiceloom is already running only opens the browser.
# Written for the bash 3.2 that ships with macOS.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

DATA="${VOICELOOM_DATA:-$HOME/Library/Application Support/Voiceloom}"
# Optional settings file; values already in the environment win.
if [ -f "$DATA/voiceloom.env" ]; then
  while IFS='=' read -r key value; do
    case "$key" in
      VOICELOOM_*|HF_*) if [ -z "${!key:-}" ]; then export "$key=$value"; fi ;;
    esac
  done < <(grep -E '^[A-Z_][A-Z0-9_]*=' "$DATA/voiceloom.env" || true)
fi

PORT="${VOICELOOM_PORT:-7860}"
PYVER="${VOICELOOM_PYTHON:-3.12}"
URL="http://127.0.0.1:${PORT}"
RUN_DIR="$DATA/run"
API_PID_FILE="$RUN_DIR/api.pid"
WORKER_PID_FILE="$RUN_DIR/worker.pid"
VENV="$ROOT/.venv"
PY="$VENV/bin/python"

export VOICELOOM_DATA="$DATA" VOICELOOM_PORT="$PORT"
export VOICELOOM_URL="${VOICELOOM_URL:-$URL}"
export HF_HUB_DISABLE_TELEMETRY=1

say() { printf 'voiceloom: %s\n' "$*"; }
die() { printf 'voiceloom: %s\n' "$*" >&2; exit 1; }

pid_alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
healthy() { curl -fsS --max-time 2 "$URL/api/health" >/dev/null 2>&1; }

# --- Second run: Voiceloom is already up, just open it --------------------------------------------------
if pid_alive "$API_PID_FILE" && healthy; then
  say "already running at $URL, opening the browser"
  open "$URL"
  exit 0
fi

# --- Prerequisites ----------------------------------------------------------------------------------------
missing=0
version_ge() { # version_ge <have> <need>: true if have >= need (major.minor)
  local hm hn nm nn
  hm="${1%%.*}"; hn="${1#*.}"; hn="${hn%%.*}"
  nm="${2%%.*}"; nn="${2#*.}"; nn="${nn%%.*}"
  [ "$hm" -gt "$nm" ] || { [ "$hm" -eq "$nm" ] && [ "$hn" -ge "$nn" ]; }
}

if command -v uv >/dev/null 2>&1; then
  HAVE_UV=1
else
  HAVE_UV=0
  if command -v "python$PYVER" >/dev/null 2>&1; then
    pyv="$("python$PYVER" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    version_ge "$pyv" 3.11 || { say "python $pyv is too old (need >= 3.11)"; missing=1; }
  else
    say "missing: uv or python$PYVER. Fix: brew install uv   (uv fetches Python $PYVER for you)"
    missing=1
  fi
fi
if command -v node >/dev/null 2>&1; then
  nodev="$(node -p 'process.versions.node')"
  version_ge "$nodev" 20.0 || { say "node $nodev is too old (need >= 20). Fix: brew upgrade node"; missing=1; }
else
  say "missing: node >= 20. Fix: brew install node"
  missing=1
fi
command -v ffmpeg >/dev/null 2>&1 || { say "missing: ffmpeg (MP3 export). Fix: brew install ffmpeg"; missing=1; }
command -v curl >/dev/null 2>&1 || { say "missing: curl"; missing=1; }
[ "$missing" -eq 0 ] || die "install the missing tools above, then run ./start.sh again"

# --- Python venv ------------------------------------------------------------------------------------------
STAMP="$VENV/.voiceloom-installed"
if [ ! -x "$PY" ] || [ ! -f "$STAMP" ] || [ "$ROOT/pyproject.toml" -nt "$STAMP" ]; then
  say "setting up the Python $PYVER environment (first run downloads a few hundred MB)"
  if [ "$HAVE_UV" -eq 1 ]; then
    uv venv --allow-existing -p "$PYVER" "$VENV"
    uv pip install -p "$VENV" -e ".[engines]"
  else
    "python$PYVER" -m venv "$VENV"
    "$PY" -m pip install --upgrade pip
    "$PY" -m pip install -e ".[engines]"
  fi
  touch "$STAMP"
fi

# --- Frontend build ---------------------------------------------------------------------------------------
DIST_INDEX="$ROOT/frontend/dist/index.html"
needs_build=0
if [ ! -f "$DIST_INDEX" ]; then
  needs_build=1
elif [ -n "$(find "$ROOT/frontend/src" "$ROOT/frontend/index.html" "$ROOT/frontend/package.json" \
            "$ROOT/frontend/vite.config.ts" -newer "$DIST_INDEX" -print -quit 2>/dev/null)" ]; then
  needs_build=1
fi
if [ "$needs_build" -eq 1 ]; then
  say "building the UI"
  if [ ! -d "$ROOT/frontend/node_modules" ] || [ "$ROOT/frontend/package.json" -nt "$ROOT/frontend/node_modules" ]; then
    npm --prefix "$ROOT/frontend" install
  fi
  npm --prefix "$ROOT/frontend" run build
fi

# --- Start the processes ----------------------------------------------------------------------------------
mkdir -p "$RUN_DIR"
chmod 700 "$DATA" 2>/dev/null || true

API_PID=""
WORKER_PID=""
stopping=0

start_api() {
  "$PY" -m voiceloom.api &
  API_PID=$!
  echo "$API_PID" > "$API_PID_FILE"
}

start_worker() {
  # No `nice` here: the worker lowers its own priority by VOICELOOM_WORKER_NICE (os.nice in the runner).
  "$PY" -m voiceloom.worker &
  WORKER_PID=$!
  echo "$WORKER_PID" > "$WORKER_PID_FILE"
}

cleanup() {
  [ "$stopping" -eq 1 ] && return
  stopping=1
  say "stopping"
  for pid in "$WORKER_PID" "$API_PID"; do
    [ -n "$pid" ] && kill -TERM "$pid" 2>/dev/null || true
  done
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if ! kill -0 "${API_PID:-0}" 2>/dev/null && ! kill -0 "${WORKER_PID:-0}" 2>/dev/null; then break; fi
    sleep 0.5
  done
  for pid in "$WORKER_PID" "$API_PID"; do
    [ -n "$pid" ] && kill -KILL "$pid" 2>/dev/null || true
  done
  rm -f "$API_PID_FILE" "$WORKER_PID_FILE"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

start_api
start_worker

say "waiting for $URL/api/health"
for _ in $(seq 1 120); do
  healthy && break
  kill -0 "$API_PID" 2>/dev/null || die "the API exited during start-up (see the output above)"
  sleep 0.5
done
healthy || die "the API did not answer on $URL within 60 s"

say "running at $URL (Ctrl+C to stop)"
open "$URL"

# --- Supervise: restart the worker if it exits (ADR-0004 recycle), stop if the API dies -------------------
while true; do
  sleep 2
  if ! kill -0 "$API_PID" 2>/dev/null; then
    die "the API exited; stopping"
  fi
  if ! kill -0 "$WORKER_PID" 2>/dev/null; then
    wait "$WORKER_PID" 2>/dev/null || true
    say "worker exited, restarting it"
    start_worker
  fi
done
