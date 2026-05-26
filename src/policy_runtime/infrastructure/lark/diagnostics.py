from __future__ import annotations

from pathlib import Path


DEFAULT_LOG_FILES = (
    ".run/lark-long.log",
    ".run/lark-long.launchctl.err",
    ".run/worker.log",
    ".run/worker.launchctl.err",
    ".run/beat.log",
)


def diagnose_lark_runtime(
    *,
    message_id: str | None = None,
    chat_id: str | None = None,
    log_files: tuple[str, ...] = DEFAULT_LOG_FILES,
    max_lines: int = 200,
) -> dict[str, object]:
    normalized_message_id = str(message_id or "").strip()
    normalized_chat_id = str(chat_id or "").strip()
    if not normalized_message_id and not normalized_chat_id:
        return {
            "ok": False,
            "reason": "message_id_or_chat_id_required",
            "matches": [],
        }

    matches: list[dict[str, object]] = []
    for log_file in log_files:
        path = Path(log_file)
        if not path.exists() or not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line_number, line in enumerate(lines, start=1):
            if normalized_message_id and normalized_message_id not in line:
                continue
            if normalized_chat_id and normalized_chat_id not in line:
                continue
            matches.append(
                {
                    "file": str(path),
                    "line_number": line_number,
                    "line": line,
                }
            )

    return {
        "ok": True,
        "message_id": normalized_message_id or None,
        "chat_id": normalized_chat_id or None,
        "match_count": len(matches),
        "matches": matches[-max(1, int(max_lines)):],
    }
