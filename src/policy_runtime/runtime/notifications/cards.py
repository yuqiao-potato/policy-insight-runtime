from __future__ import annotations

from typing import Any

from policy_runtime.infrastructure.config import RuntimeSettings
from policy_runtime.runtime.notifications.receipt import LARK_CARD_RECEIPT_ACTION

_STRUCTURED_CARD_SECTION_TITLES = (
    "突发判断",
    "核心事实",
    "你为什么收到",
    "需确认的动作",
    "提醒节奏",
    "业务含义",
    "当前风险 / 待确认",
    "下一步关注",
    "今日判断",
    "重点变化",
    "仍需关注",
    "市场含义",
    "关注风险",
    "数据状态",
    "数据异常",
    "原文链接",
)
_BREAKING_TAG_GROUP = "`群聊广播` `高优先级` `无需确认`"
_BREAKING_TAG_DM = "`重要通知` `私聊确认` `需签收`"


def build_notification_card(
    *,
    title: str,
    body: str,
    include_action: bool,
    notification_id: str,
    notification_key: str,
    user_open_id: str | None = None,
    reminder_intro: str = "",
    action_text: str = "确认收到",
) -> dict[str, Any]:
    is_breaking = _is_breaking_notification(
        notification_key=notification_key,
        title=title,
        body=body,
    )
    elements = _build_body_elements(
        body,
        notification_key=notification_key,
        title=title,
        include_action=include_action,
        reminder_intro=reminder_intro,
        is_breaking=is_breaking,
    )

    if include_action:
        if not user_open_id:
            raise ValueError("user_open_id is required when include_action is true")
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": action_text},
                        "type": "primary",
                        "value": {
                            "action": LARK_CARD_RECEIPT_ACTION,
                            "notification_id": notification_id,
                            "notification_key": notification_key,
                            "user_open_id": user_open_id,
                        },
                    }
                ],
            }
        )

    return {
        "config": {"wide_screen_mode": True, "enable_forward": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": _resolve_header_template(
                notification_key=notification_key,
                title=title,
                body=body,
                include_action=include_action,
            ),
        },
        "elements": elements,
    }


def _build_body_elements(
    body: str,
    *,
    notification_key: str,
    title: str,
    include_action: bool,
    reminder_intro: str,
    is_breaking: bool,
) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    if is_breaking:
        tag_line = _BREAKING_TAG_DM if include_action else _BREAKING_TAG_GROUP
        elements.append({"tag": "markdown", "content": tag_line})
        if include_action:
            elements.append(
                {
                    "tag": "markdown",
                    "content": _render_structured_block(
                        "你为什么收到",
                        "这条消息被标记为重要通知，并与你负责的市场跟踪范围相关，所以系统除了群里广播外，还单独私聊提醒你确认已知晓。",
                    ),
                }
            )
        if reminder_intro.strip():
            elements.append({"tag": "markdown", "content": reminder_intro.strip()})
        elements.extend(_build_structured_body_elements(body))
        if include_action:
            elements.append(
                {
                    "tag": "markdown",
                    "content": _render_structured_block(
                        "需确认的动作",
                        "请确认你已收到并知晓这条动态。群里的广播不要求确认，但这条私聊提醒代表该事件已被判定为需要落到个人知晓闭环。",
                    ),
                }
            )
            elements.append(
                {
                    "tag": "markdown",
                    "content": _render_structured_block(
                        "提醒节奏",
                        _breaking_reminder_schedule(),
                    ),
                }
            )
        return elements

    if reminder_intro.strip():
        elements.append({"tag": "markdown", "content": reminder_intro.strip()})
    elements.extend(_build_structured_body_elements(body))
    return elements


def _build_structured_body_elements(body: str) -> list[dict[str, Any]]:
    sections = _split_structured_sections(body)
    if not sections:
        return [{"tag": "markdown", "content": body.strip()}]
    return [{"tag": "markdown", "content": content} for content in sections]


def _split_structured_sections(body: str) -> list[str]:
    lines = [line.rstrip() for line in body.splitlines()]
    sections: list[str] = []
    current_heading = ""
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_heading, current_lines
        if not current_heading and not current_lines:
            return
        content_lines = [line for line in current_lines if line.strip()]
        if current_heading:
            if content_lines:
                sections.append(f"**{current_heading}**\n" + "\n".join(content_lines))
            else:
                sections.append(f"**{current_heading}**")
        else:
            plain = "\n".join(content_lines).strip()
            if plain:
                sections.append(plain)
        current_heading = ""
        current_lines = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        heading, inline_content = _match_structured_heading(line)
        if heading:
            flush()
            current_heading = heading
            if inline_content:
                current_lines.append(inline_content)
            continue
        current_lines.append(line)
    flush()
    return sections


def _match_structured_heading(line: str) -> tuple[str, str]:
    for title in _STRUCTURED_CARD_SECTION_TITLES:
        if line == title:
            return title, ""
        if line.startswith(f"{title}："):
            return title, line[len(title) + 1 :].strip()
        if line.startswith(f"{title}:"):
            return title, line[len(title) + 1 :].strip()
    return "", ""


def _render_structured_block(title: str, content: str) -> str:
    stripped = content.strip()
    if not stripped:
        return f"**{title}**"
    return f"**{title}**\n{stripped}"


def _breaking_reminder_schedule() -> str:
    settings = RuntimeSettings.from_env()
    return (
        f"若未确认，系统每 {settings.notification_receipt_remind_interval_hours} 小时提醒一次，"
        f"{settings.notification_receipt_ttl_hours} 小时后停止自动提醒。"
    )


def _is_breaking_notification(
    *,
    notification_key: str,
    title: str,
    body: str,
) -> bool:
    normalized_key = str(notification_key or "").strip().lower().replace("_", "-")
    return normalized_key in {"breaking-news", "breaking-news-alert"}


def _resolve_header_template(
    *,
    notification_key: str,
    title: str,
    body: str,
    include_action: bool,
) -> str:
    if _is_breaking_notification(
        notification_key=notification_key,
        title=title,
        body=body,
    ) and not include_action:
        return "red"
    return "blue"
