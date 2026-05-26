from policy_runtime.runtime.executors.capability_intro import execute_capability_intro


def test_capability_intro_returns_safe_capability_summary():
    answer = execute_capability_intro("你能做什么")
    assert "监管机构" in answer


def test_capability_intro_answers_self_learning_question_explicitly():
    answer = execute_capability_intro("你会自我学习吗")
    assert "不会自动自我学习" in answer
    assert "线程上下文" in answer
    assert "人工调整规则" in answer
