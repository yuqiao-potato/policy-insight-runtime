from policy_runtime.contracts.runtime import RuntimeResult
from policy_runtime.runtime.executors.daily_briefing_dispatch import execute_daily_briefing_dispatch


def test_execute_daily_briefing_dispatch_maps_success_payload(monkeypatch):
    captured_kwargs = {}

    def fake_generate(**kwargs):
        captured_kwargs.update(kwargs)
        return {
            "sent": True,
            "chat_id": "oc_test_group",
            "item_count": 3,
            "generated_at": "2026-05-21T15:00:00+08:00",
            "message_id": "msg-1",
            "target_ids": ["oc_test_group"],
            "response_refs": ["msg-1"],
        }

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        fake_generate,
    )

    result = execute_daily_briefing_dispatch()

    assert isinstance(result, RuntimeResult)
    assert captured_kwargs == {"chat_id": None, "countries": None, "scan_limit": 500}
    assert (
        result.answer
        == "已触发发送：今日简报已发送到 1 个默认群；本次生成 3 条内容；"
        "生成时间为 2026-05-21T15:00:00+08:00；消息引用为 msg-1。"
    )
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "sent",
        "target_ids": ["oc_test_group"],
        "item_count": 3,
        "generated_at": "2026-05-21T15:00:00+08:00",
        "message_id": "msg-1",
    }


def test_execute_daily_briefing_dispatch_maps_falsey_sent_as_failure(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        lambda **_kwargs: {
            "sent": False,
            "item_count": 2,
            "generated_at": "2026-05-21T16:00:00+08:00",
            "message_id": "msg-2",
            "target_ids": ["oc_a", "oc_b"],
        },
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：日报发送链路未返回成功结果。"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": ["oc_a", "oc_b"],
        "item_count": 2,
        "generated_at": "2026-05-21T16:00:00+08:00",
        "message_id": "msg-2",
    }


def test_execute_daily_briefing_dispatch_maps_generic_exception_as_failure(monkeypatch):
    def fake_generate(**_kwargs):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        fake_generate,
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：upstream unavailable"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": [],
        "item_count": 0,
        "generated_at": "",
        "message_id": "",
    }


def test_execute_daily_briefing_dispatch_maps_malformed_payload_as_failure(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        lambda **_kwargs: {"sent": True, "item_count": "NaN"},
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：日报发送结果格式不合法。"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": [],
        "item_count": 0,
        "generated_at": "",
        "message_id": "",
    }


def test_execute_daily_briefing_dispatch_rejects_non_boolean_sent(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        lambda **_kwargs: {"sent": "false", "target_ids": ["oc_a"], "item_count": 1},
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：日报发送结果格式不合法。"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": [],
        "item_count": 0,
        "generated_at": "",
        "message_id": "",
    }


def test_execute_daily_briefing_dispatch_rejects_scalar_target_ids(monkeypatch):
    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        lambda **_kwargs: {"sent": False, "target_ids": "oc_group_1", "item_count": 1},
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：日报发送结果格式不合法。"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": [],
        "item_count": 0,
        "generated_at": "",
        "message_id": "",
    }


def test_execute_daily_briefing_dispatch_maps_missing_default_group_as_failure(monkeypatch):
    def fake_generate(**_kwargs):
        raise ValueError("No latest push target provided and no default group targets configured")

    monkeypatch.setattr(
        "policy_runtime.runtime.executors.daily_briefing_dispatch.generate_runtime_latest_push",
        fake_generate,
    )

    result = execute_daily_briefing_dispatch()

    assert result.answer == "发送失败：当前未配置默认日报群，无法发送今日简报。"
    assert result.trace == {
        "presentation_mode": "dispatch",
        "dispatch_status": "failed",
        "target_ids": [],
        "item_count": 0,
        "generated_at": "",
        "message_id": "",
    }
