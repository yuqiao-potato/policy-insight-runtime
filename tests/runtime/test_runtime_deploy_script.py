from __future__ import annotations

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
    assert "curl -fsS --max-time 3 \"$HEALTH_BASE_URL$path\"" in script
    assert "wait_for_health \"/health/live\"" in script
    assert "wait_for_health \"/health/ready\"" in script
    assert "ops-diagnostics" in script


def test_update_and_restart_script_uses_project_scoped_pid_files_not_global_kill() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert "pkill -f" not in script
    assert "killall" not in script
    assert "runtime-api.pid" in script
    assert "runtime-worker.pid" in script
    assert "runtime-beat.pid" in script
    assert "lark-long.pid" in script
    assert "policy_insight_runtime_lark_long.lock" in script


def test_update_and_restart_script_requires_env_file_without_printing_secrets() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert "ENV_FILE=\"${PI_RUNTIME_ENV_FILE:-$ROOT_DIR/.env.prod}\"" in script
    assert "source \"$ENV_FILE\"" in script
    assert "PI_DATABASE_URL" in script
    assert "cat \"$ENV_FILE\"" not in script
    assert "set -x" not in script


def test_runtime_deploy_readme_gives_single_command_and_log_paths() -> None:
    readme = README.read_text(encoding="utf-8")

    assert "bash deploy/runtime/update-and-restart.sh" in readme
    assert "/home/custom/apps/policy-insight-runtime" in readme
    assert ".run/api.log" in readme
    assert ".run/worker.log" in readme
    assert ".run/beat.log" in readme
    assert ".run/lark-long.log" in readme
