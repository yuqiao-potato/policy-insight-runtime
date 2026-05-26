from __future__ import annotations

import fcntl
import os
import tempfile
from pathlib import Path

from celery.apps.beat import Beat

from policy_insight.core.celery_app import celery_app

_BEAT_LOCK_FILE_PATH = Path(tempfile.gettempdir()) / "policy_insight_beat.lock"


def _acquire_single_instance_lock() -> object:
    _BEAT_LOCK_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = _BEAT_LOCK_FILE_PATH.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.seek(0)
        existing_pid = handle.read().strip() or None
        handle.close()
        suffix = f" (pid={existing_pid})" if existing_pid else ""
        raise RuntimeError(f"Another beat instance is already running{suffix}") from exc
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def _release_single_instance_lock(handle: object) -> None:
    try:
        if hasattr(handle, "seek"):
            handle.seek(0)
        if hasattr(handle, "truncate"):
            handle.truncate()
        if hasattr(handle, "flush"):
            handle.flush()
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


def main() -> None:
    lock_handle = _acquire_single_instance_lock()
    try:
        beat = Beat(app=celery_app)
        raise SystemExit(beat.run())
    finally:
        _release_single_instance_lock(lock_handle)


if __name__ == "__main__":
    main()


__all__ = ["main"]
