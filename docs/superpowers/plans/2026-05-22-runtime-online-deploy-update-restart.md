# Runtime Online Deploy Update-Restart Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a single repo-local shell script that a `custom` user can run on the production server to pull `main`, install dependencies, apply migrations, restart the runtime processes, and verify health without touching other projects.

**Architecture:** Keep the deployment entrypoint as a plain Bash script under `deploy/runtime/` so it can be run directly on the server. The script will derive the repo root from its own location, load `.env.prod`, stop and start only the four runtime processes managed by this repository, and verify readiness with the existing health endpoints plus `ops-diagnostics`. Add lightweight tests that treat the script as a contract so we can safely evolve it later.

**Tech Stack:** Bash, git, virtualenv / pip, Alembic, curl, pytest.

---

### Task 1: Lock the Script Contract with Tests

**Files:**
- Create: `tests/runtime/test_runtime_deploy_script.py`

- [x] **Step 1: Write the failing test**

```python
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/runtime/update-and-restart.sh"
README = ROOT / "deploy/runtime/README.md"

def test_update_and_restart_script_documents_safe_one_click_flow() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert "git pull --ff-only origin \"$PI_DEPLOY_BRANCH\"" in script
    assert "python -m venv \"$VENV_DIR\"" in script
    assert "\"$PYTHON_BIN\" -m pip install -e \"$ROOT_DIR\"" in script
    assert "\"$ALEMBIC_BIN\" upgrade head" in script
    assert "policy-runtime serve" in script
    assert "policy-runtime worker" in script
    assert "policy-runtime beat" in script
    assert "policy-runtime lark-long" in script
    assert "curl -fsS \"$HEALTH_BASE_URL/health/live\"" in script
    assert "curl -fsS \"$HEALTH_BASE_URL/health/ready\"" in script
    assert "ops-diagnostics" in script
```

- [x] **Step 2: Run test to verify it fails**

Run:

```bash
./.venv/bin/pytest -q tests/runtime/test_runtime_deploy_script.py
```

Expected: FAIL with `FileNotFoundError` for `deploy/runtime/update-and-restart.sh`.

### Task 2: Implement the Deploy Script and README

**Files:**
- Create: `deploy/runtime/update-and-restart.sh`
- Create: `deploy/runtime/README.md`

- [ ] **Step 1: Add the script**

```bash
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

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "required command not found: $1" >&2
    exit 1
  }
}

stop_pid_file() {
  local pid_file="$1"
  if [[ -f "$pid_file" ]]; then
    local pid
    pid="$(tr -d '[:space:]' < "$pid_file" || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1; then
      kill "$pid" >/dev/null 2>&1 || true
    fi
    rm -f "$pid_file"
  fi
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

git pull --ff-only origin "$PI_DEPLOY_BRANCH"

"$PYTHON_BIN" -m pip install -U pip
"$PYTHON_BIN" -m pip install -e "$ROOT_DIR"

mkdir -p "$RUN_DIR"

stop_pid_file "$API_PID_FILE"
stop_pid_file "$WORKER_PID_FILE"
stop_pid_file "$BEAT_PID_FILE"
stop_pid_file "$LARK_LONG_PID_FILE"
stop_current_repo_processes "policy-runtime serve"
stop_current_repo_processes "policy-runtime worker"
stop_current_repo_processes "policy-runtime beat"
stop_current_repo_processes "policy-runtime lark-long"
rm -f "$LARK_LONG_LOCK_FILE" || true

"$ALEMBIC_BIN" upgrade head

start_service "$API_LOG_FILE" "$API_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" serve --host 127.0.0.1 --port 8000
start_service "$WORKER_LOG_FILE" "$WORKER_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" worker
start_service "$BEAT_LOG_FILE" "$BEAT_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" beat
start_service "$LARK_LONG_LOG_FILE" "$LARK_LONG_PID_FILE" "$ROOT_DIR/.venv/bin/policy-runtime" lark-long

HEALTH_BASE_URL="${HEALTH_BASE_URL:-http://127.0.0.1:8000}"
wait_for_health "/health/live"
wait_for_health "/health/ready"
"$PYTHON_BIN" -m policy_runtime.app.cli ops-diagnostics

echo "deploy complete"
```

- [ ] **Step 2: Add the README**

```md
# Runtime Deploy Helper

Run from the repo root on the production server:

```bash
bash deploy/runtime/update-and-restart.sh
```

The script:

- pulls `main`
- installs the editable package into `.venv`
- runs `alembic upgrade head`
- restarts `serve`, `worker`, `beat`, and `lark-long`
- checks `/health/live`, `/health/ready`, and `ops-diagnostics`

Logs:

- `.run/api.log`
- `.run/worker.log`
- `.run/beat.log`
- `.run/lark-long.log`

It only stops processes owned by this repository root and uses repo-local pid files.
```

- [ ] **Step 3: Make the script executable**

Run:

```bash
chmod +x deploy/runtime/update-and-restart.sh
```

### Task 3: Verify and Commit

**Files:**
- Modify: `tests/runtime/test_runtime_deploy_script.py`
- Modify: `deploy/runtime/update-and-restart.sh`
- Modify: `deploy/runtime/README.md`

- [ ] **Step 1: Run the deploy-script tests**

Run:

```bash
./.venv/bin/pytest -q tests/runtime/test_runtime_deploy_script.py
```

Expected: PASS.

- [ ] **Step 2: Run a quick shell sanity check**

Run:

```bash
bash -n deploy/runtime/update-and-restart.sh
```

Expected: no output.

- [ ] **Step 3: Commit the deployment helper**

Run:

```bash
git add tests/runtime/test_runtime_deploy_script.py deploy/runtime/update-and-restart.sh deploy/runtime/README.md docs/superpowers/plans/2026-05-22-runtime-online-deploy-update-restart.md
git commit -m "feat: add online deploy restart script"
```

