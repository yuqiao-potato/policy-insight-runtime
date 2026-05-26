from policy_runtime.runtime.executors import ops_status as ops_status_executor


def test_execute_ops_status_answer_renders_multiline_bullets(monkeypatch):
    monkeypatch.setattr(
        ops_status_executor,
        "summarize_public_runtime_status",
        lambda: {
            "runtime_ok": True,
            "database_ready": True,
            "lark_configured": False,
            "router_llm_configured": True,
            "scheduler_observable": False,
        },
    )

    answer = ops_status_executor.execute_ops_status_answer("现在状态如何")
    lines = answer.splitlines()

    assert lines[0] == "当前运行状态：运行正常。"
    assert any(line.startswith("- 数据库：") for line in lines[1:])
    assert any(line.startswith("- Lark 接入：") for line in lines[1:])
    assert any(line.startswith("- 路由 LLM：") for line in lines[1:])
    assert any(line.startswith("- 调度观测：") for line in lines[1:])
    assert all(line.startswith("- ") for line in lines[1:])
