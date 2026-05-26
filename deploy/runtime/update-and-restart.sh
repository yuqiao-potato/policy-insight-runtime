#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

SCRIPT_DIR="$(cd -- "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
PI_DEPLOY_BRANCH="${PI_DEPLOY_BRANCH:-main}"
ENV_FILE="${PI_RUNTIME_ENV_FILE:-$ROOT_DIR/.env.prod}"
VENV_DIR="${VENV_DIR:-$ROOT_DIR/.venv}"
PYTHON_BIN="$VENV_DIR/bin/python"
PIP_BIN="$VENV_DIR/bin/pip"
ALEMBIC_BIN="$VENV_DIR/bin/alembic"
RUN_DIR="$ROOT_DIR/.run"
API_PID_FILE="$RUN_DIR/runtime-api.pid"
WORKER_PID_FILE="$RUN_DIR/runtime-worker.pid"
BEAT_PID_FILE="$RUN_DIR/runtime-beat.pid"
LARK_LONG_PID_FILE="$RUN_DIR/lark-long.pid"
API_LOG_FILE="$RUN_DIR/api.log"
WORKER_LOG_FILE="$RUN_DIR/worker.log"
BEAT_LOG_FILE="$RUN_DIR/beat.log"
LARK_LONG_LOG_FILE="$RUN_DIR/lark-long.log"
LARK_LONG_LOCK_FILE="/tmp/policy_insight_runtime_lark_long.lock"
HEALTH_BASE_URL="${HEALTH_BASE_URL:-http://127.0.0.1:8000}"

log() {
  printf '[deploy] %s\n' "$*"
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "required command not found: $1" >&2
    exit 1
  }
}

stop_pid_file() {
  local pid_file="$1"
  if [[ ! -f "$pid_file" ]]; then
    return 0
  fi

  local pid
  pid="$(tr -d '[:space:]' < "$pid_file" || true)"
  if [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1; then
    kill "$pid" >/dev/null 2>&1 || true
    for _ in $(seq 1 20); do
      if ! kill -0 "$pid" >/dev/null 2>&1; then
        break
      fi
      sleep 0.5
    done
    if kill -0 "$pid" >/dev/null 2>&1; then
      kill -TERM "$pid" >/dev/null 2>&1 || true
    fi
  fi
  rm -f "$pid_file"
}

stop_current_repo_processes() {
  local pattern="$1"
  while IFS= read -r pid; do
    [[ -n "$pid" ]] || continue
    if [[ "$(readlink "/proc/$pid/cwd" 2>/dev/null || true)" == "$ROOT_DIR" ]]; then
      kill "$pid" >/dev/null 2>&1 || true
    fi
  done < <(pgrep -f "$pattern" 2>/dev/null || true)
}

start_service() {
  local log_file="$1"
  local pid_file="$2"
  shift 2
  nohup "$@" > "$log_file" 2>&1 &
  local pid="$!"
  printf '%s\n' "$pid" > "$pid_file"
  sleep 1
  if ! kill -0 "$pid" >/dev/null 2>&1; then
    tail -n 80 "$log_file" >&2 || true
    echo "service failed to start: $*" >&2
    exit 1
  fi
}

wait_for_health() {
  local path="$1"
  local attempts=60
  local i
  for i in $(seq 1 "$attempts"); do
    if curl -fsS --max-time 3 "$HEALTH_BASE_URL$path" >/dev/null; then
      return 0
    fi
    sleep 2
  done
  echo "health check failed: $path" >&2
  tail -n 80 "$API_LOG_FILE" >&2 || true
  tail -n 80 "$LARK_LONG_LOG_FILE" >&2 || true
  exit 1
}

cd "$ROOT_DIR"

if [[ "$(git branch --show-current)" != "$PI_DEPLOY_BRANCH" ]]; then
  echo "must run from branch $PI_DEPLOY_BRANCH" >&2
  exit 1
fi

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "tracked changes are present; commit or stash them before deploying" >&2
  exit 1
fi

require_command git
require_command curl
require_command pgrep
require_command readlink

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing env file: $ENV_FILE" >&2
  exit 1
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  log "creating virtualenv at $VENV_DIR"
  if command -v python >/dev/null 2>&1; then
    python -m venv "$VENV_DIR"
  else
    python3 -m venv "$VENV_DIR"
  fi
fi

set -a
source "$ENV_FILE"
set +a
export PI_RUNTIME_ENV_FILE="$ENV_FILE"
: "${PI_DATABASE_URL:?PI_DATABASE_URL must be set in $ENV_FILE}"

log "pulling $PI_DEPLOY_BRANCH"
git pull --ff-only origin "$PI_DEPLOY_BRANCH"

log "installing dependencies"
"$PYTHON_BIN" -m pip install -U pip
"$PYTHON_BIN" -m pip install -e "$ROOT_DIR"

mkdir -p "$RUN_DIR"

log "stopping existing runtime processes"
stop_pid_file "$API_PID_FILE"
stop_pid_file "$WORKER_PID_FILE"
stop_pid_file "$BEAT_PID_FILE"
stop_pid_file "$LARK_LONG_PID_FILE"
stop_current_repo_processes "policy-runtime serve"
stop_current_repo_processes "policy-runtime worker"
stop_current_repo_processes "policy-runtime beat"
stop_current_repo_processes "policy-runtime lark-long"
rm -f "$LARK_LONG_LOCK_FILE" || true

log "running database migrations"
"$ALEMBIC_BIN" upgrade head

log "starting runtime services"
start_service "$API_LOG_FILE" "$API_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" serve --host 127.0.0.1 --port 8000
start_service "$WORKER_LOG_FILE" "$WORKER_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" worker
start_service "$BEAT_LOG_FILE" "$BEAT_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" beat
start_service "$LARK_LONG_LOG_FILE" "$LARK_LONG_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" lark-long

log "checking runtime health"
wait_for_health "/health/live"
wait_for_health "/health/ready"
"$PYTHON_BIN" -m policy_runtime.app.cli ops-diagnostics

log "deploy complete"
log "logs: $API_LOG_FILE $WORKER_LOG_FILE $BEAT_LOG_FILE $LARK_LONG_LOG_FILE"
