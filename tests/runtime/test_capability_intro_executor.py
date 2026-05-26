from policy_runtime.runtime.executors.capability_intro import execute_capability_intro


def test_execute_capability_intro_answers_public_safe_policy_storage_question() -> None:
    answer = execute_capability_intro("现在你的政策数据存储在哪？")

    assert "原文证据" in answer
    assert "政策事件" in answer
    assert "知识结论" in answer
    assert "飞书多维表" in answer
    assert "政策事件库" in answer
    assert "来源证据库" in answer
    assert "国家时间线" in answer
    assert "管理层摘要视图" in answer
    assert "运营跟进视图" in answer
    assert "连接串" in answer
    assert "服务器地址" in answer
    assert "密钥" in answer
    assert "不会" in answer


def test_execute_capability_intro_answers_database_or_knowledge_base_followup() -> None:
    answer = execute_capability_intro("这些数据存在数据库还是知识库？")

    assert "两者都有" in answer
    assert "证据库" in answer
    assert "事件库" in answer
    assert "知识检索层" in answer


def test_execute_capability_intro_answers_daily_briefing_quality_standard_question() -> None:
    answer = execute_capability_intro("不要执行推送，只解释日报质量标准")

    assert "不触发发送" in answer
    assert "高信号" in answer
    assert "来源" in answer
    assert "事实" in answer
    assert "判断" in answer
    assert "管理层" in answer
