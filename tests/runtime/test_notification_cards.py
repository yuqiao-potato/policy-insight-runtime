from __future__ import annotations

from policy_runtime.runtime.notifications.cards import build_notification_card


def test_build_notification_card_renders_breaking_group_card_with_alert_header() -> None:
    card = build_notification_card(
        title="突发监管动态",
        body=(
            "突发判断\n"
            "坦桑尼亚暂停新 slot / route licence 发放，进入窗口短期收紧。\n\n"
            "核心事实\n"
            "Gaming Board of Tanzania 发布通知，暂停新的 slot machine / route operation licences。\n\n"
            "业务含义\n"
            "短期内新增扩张窗口收紧，需要升级关注。\n\n"
            "当前风险 / 待确认\n"
            "- 暂停范围是否覆盖全部 route variants 仍待确认。\n\n"
            "下一步关注\n"
            "- 跟踪官方 FAQ、执行细则和恢复条件。\n\n"
            "原文链接\n"
            "- [监管原文](https://example.com/tz-breaking)"
        ),
        include_action=False,
        notification_id="notif-breaking-1",
        notification_key="breaking-news",
    )

    assert card["header"]["template"] == "red"
    assert card["elements"][0]["content"] == "`群聊广播` `高优先级` `无需确认`"
    assert card["elements"][1]["content"].startswith("**突发判断**")
    assert any("**核心事实**" in element["content"] for element in card["elements"])
    assert any("**业务含义**" in element["content"] for element in card["elements"])


def test_build_notification_card_splits_structured_body_into_section_markdowns() -> None:
    card = build_notification_card(
        title="每日简报",
        body=(
            "今日判断：过去24小时未发现高信号新增政策、监管或市场事件。\n\n"
            "仍需关注\n"
            "1. 坦桑尼亚 | [Tanzania licensing pause remains in effect](https://example.com/tz)\n"
            "说明：继续观察后续细则。\n\n"
            "数据状态\n"
            "最近一条证据时间：2026-05-18T10:00:00+00:00"
        ),
        include_action=False,
        notification_id="notif-1",
        notification_key="generated_latest_push",
    )

    assert card["header"]["title"]["content"] == "每日简报"
    assert [element["tag"] for element in card["elements"]] == ["markdown", "markdown", "markdown"]
    assert card["elements"][0]["content"] == "**今日判断**\n过去24小时未发现高信号新增政策、监管或市场事件。"
    assert "**仍需关注**" in card["elements"][1]["content"]
    assert "Tanzania licensing pause remains in effect" in card["elements"][1]["content"]
    assert "**数据状态**" in card["elements"][2]["content"]


def test_build_notification_card_enriches_breaking_dm_card_with_ack_sections() -> None:
    card = build_notification_card(
        title="重要通知待确认",
        body=(
            "突发判断\n"
            "坦桑尼亚监管动作已升级为重点跟踪事项。\n\n"
            "核心事实\n"
            "Gaming Board of Tanzania 发布通知，暂停新的 slot machine / route operation licences。\n\n"
            "业务含义\n"
            "会影响该国新增牌照进入预期。\n\n"
            "当前风险 / 待确认\n"
            "- 是否附带过渡期安排仍待确认。\n\n"
            "下一步关注\n"
            "- 盯后续细则与 FAQ。\n\n"
            "原文链接\n"
            "- [监管原文](https://example.com/tz-breaking)"
        ),
        include_action=True,
        notification_id="notif-breaking-2",
        notification_key="breaking-news",
        user_open_id="ou_9",
        action_text="确认收到",
    )

    assert card["header"]["template"] == "blue"
    assert card["elements"][0]["content"] == "`重要通知` `私聊确认` `需签收`"
    assert any("**你为什么收到**" in element["content"] for element in card["elements"])
    assert any("**需确认的动作**" in element["content"] for element in card["elements"])
    assert any("**提醒节奏**" in element["content"] for element in card["elements"])
    assert card["elements"][-1]["tag"] == "action"
    assert card["elements"][-1]["actions"][0]["text"]["content"] == "确认收到"


def test_build_notification_card_keeps_reminder_intro_and_action_button() -> None:
    card = build_notification_card(
        title="重要通知",
        body="今日判断\n暂无新增高信号事件。",
        include_action=True,
        notification_id="notif-2",
        notification_key="daily-briefing",
        user_open_id="ou_1",
        reminder_intro="请确认收到这条重要政策通知。该消息为自动提醒。",
        action_text="确认收到",
    )

    assert card["elements"][0] == {
        "tag": "markdown",
        "content": "请确认收到这条重要政策通知。该消息为自动提醒。",
    }
    assert card["elements"][-1]["tag"] == "action"
    assert card["elements"][-1]["actions"][0]["text"]["content"] == "确认收到"
