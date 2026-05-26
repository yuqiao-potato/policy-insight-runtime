from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.operations.service import generate_runtime_latest_push


def _failure_trace(
    *,
    target_ids: list[str] | None = None,
    item_count: int = 0,
    generated_at: str = "",
    message_id: str = "",
) -> dict[str, object]:
    return {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": list(target_ids or []),
        "item_count": item_count,
        "generated_at": generated_at,
        "message_id": message_id,
    }


def execute_daily_briefing_dispatch() -> RuntimeResult:
    try:
        payload = generate_runtime_latest_push(chat_id=None, countries=None, scan_limit=500)
    except ValueError as exc:
        message = str(exc)
        if "No latest push target provided" in message:
            message = "发送失败：当前未配置默认日报群，无法发送今日简报。"
        else:
            message = f"发送失败：{message}"
        return RuntimeResult(
            answer=message,
            trace=_failure_trace(),
        )
    except Exception as exc:
        return RuntimeResult(
            answer=f"发送失败：{exc}",
            trace=_failure_trace(),
        )

    if not isinstance(payload, dict):
        return RuntimeResult(
            answer="发送失败：日报发送结果格式不合法。",
            trace=_failure_trace(),
        )

    try:
        sent = payload.get("sent")
        if not isinstance(sent, bool):
            raise TypeError("sent must be a bool")

        raw_target_ids = payload.get("target_ids") or []
        if not isinstance(raw_target_ids, (list, tuple)):
            raise TypeError("target_ids must be a list or tuple")
        target_ids = list(raw_target_ids)

        item_count = int(payload.get("item_count") or 0)
        generated_at = str(payload.get("generated_at") or "").strip()
        message_id = str(payload.get("message_id") or "").strip()
    except (TypeError, ValueError):
        return RuntimeResult(
            answer="发送失败：日报发送结果格式不合法。",
            trace=_failure_trace(),
        )

    if sent:
        answer = (
            f"已触发发送：今日简报已发送到 {len(target_ids)} 个默认群；"
            f"本次生成 {item_count} 条内容；"
            f"生成时间为 {generated_at or '未知'}；"
            f"消息引用为 {message_id or '未知'}。"
        )
        return RuntimeResult(
            answer=answer,
            trace={
                "presentation_mode": "dispatch",
                "dispatch_status": "sent",
                "target_ids": target_ids,
                "item_count": item_count,
                "generated_at": generated_at,
                "message_id": message_id,
            },
        )

    return RuntimeResult(
        answer="发送失败：日报发送链路未返回成功结果。",
        trace=_failure_trace(
            target_ids=target_ids,
            item_count=item_count,
            generated_at=generated_at,
            message_id=message_id,
        ),
    )
