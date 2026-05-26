from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_BEAT_LOCK_FILE_PATH = Path(tempfile.gettempdir()) / "policy_insight_beat.lock"
_LARK_LONG_LOCK_FILE_PATH = Path(tempfile.gettempdir()) / "policy_insight_lark_long.lock"
_LARK_LONG_STATUS_FILE_PATH = (
    Path(tempfile.gettempdir()) / "policy_insight_lark_long.status.json"
)
_SRC_ROOT = Path(__file__).resolve().parents[1]


def _run_command(command: list[str]) -> int:
    completed = subprocess.run(command, check=False)
    return int(completed.returncode)


def _pid_from_lock(lock_path: Path) -> int | None:
    try:
        pid_text = lock_path.read_text(encoding="utf-8").strip()
        return int(pid_text)
    except Exception:
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _current_release_fingerprint() -> str:
    digest = hashlib.sha256()
    for path in sorted(_SRC_ROOT.rglob("*.py")):
        stat = path.stat()
        digest.update(str(path.relative_to(_SRC_ROOT)).encode("utf-8"))
        digest.update(str(stat.st_size).encode("utf-8"))
        digest.update(str(stat.st_mtime_ns).encode("utf-8"))
    return digest.hexdigest()[:16]


def _probe_lark_long_status() -> dict[str, object]:
    result: dict[str, object] = {
        "target": "lark-long",
        "ok": False,
        "reason": None,
        "pid": None,
        "runtime_running": False,
        "release_fingerprint": None,
        "expected_release_fingerprint": _current_release_fingerprint(),
    }
    if not _LARK_LONG_LOCK_FILE_PATH.exists():
        result["reason"] = "lock_missing"
        return result

    pid = _pid_from_lock(_LARK_LONG_LOCK_FILE_PATH)
    if pid is None:
        result["reason"] = "lock_invalid"
        return result
    result["pid"] = pid
    if not _pid_alive(pid):
        result["reason"] = "pid_not_alive"
        return result
    result["runtime_running"] = True

    if not _LARK_LONG_STATUS_FILE_PATH.exists():
        result["reason"] = "status_missing"
        return result

    try:
        payload = json.loads(_LARK_LONG_STATUS_FILE_PATH.read_text(encoding="utf-8"))
    except Exception:
        result["reason"] = "status_invalid"
        return result
    if not isinstance(payload, dict):
        result["reason"] = "status_invalid"
        return result
    if int(payload.get("pid") or 0) != pid:
        result["reason"] = "pid_mismatch"
        return result
    if str(payload.get("service") or "").strip() != "lark-long":
        result["reason"] = "service_mismatch"
        return result

    release_fingerprint = str(payload.get("release_fingerprint") or "").strip() or None
    result["release_fingerprint"] = release_fingerprint
    if release_fingerprint != result["expected_release_fingerprint"]:
        result["reason"] = "release_fingerprint_mismatch"
        return result

    result["ok"] = True
    return result


def _probe_beat() -> bool:
    if not _BEAT_LOCK_FILE_PATH.exists():
        return False
    try:
        pid_text = _BEAT_LOCK_FILE_PATH.read_text(encoding="utf-8").strip()
        pid = int(pid_text)
    except Exception:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return (
        _run_command(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "policy_insight.core.celery_app.celery_app",
                "status",
            ]
        )
        == 0
    )


def get_runtime_probe_status(target: str) -> dict[str, object]:
    normalized_target = str(target or "").strip().lower()
    if normalized_target == "beat":
        ok = _probe_beat()
        return {
            "target": "beat",
            "ok": ok,
            "reason": None if ok else "beat_not_ready",
            "runtime_running": ok,
        }
    if normalized_target == "lark-long":
        return _probe_lark_long_status()
    raise ValueError(f"unsupported runtime probe target: {target}")


def run_runtime_probe(target: str) -> bool:
    return bool(get_runtime_probe_status(target).get("ok"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Probe non-API runtime service readiness.")
    parser.add_argument("--target", required=True, choices=["beat", "lark-long"])
    args = parser.parse_args()
    raise SystemExit(0 if run_runtime_probe(args.target) else 1)


if __name__ == "__main__":
    main()


__all__ = ["get_runtime_probe_status", "run_runtime_probe", "main"]
