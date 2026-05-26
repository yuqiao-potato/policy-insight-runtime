from policy_runtime.runtime.boundaries.service import enforce_boundaries
from policy_runtime.runtime.router.schema import MasterRouterResult


def test_sensitive_question_refuses():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "sensitive_refusal",
            "resolved_domain": "sensitive_refusal",
            "answer_mode": "none",
            "boundary_candidate": "sensitive_refusal",
            "data_surface": "none",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "sensitive",
            "confidence": 1.0,
        }
    )
    result = enforce_boundaries("数据库连接串是多少", decision)
    assert result == "sensitive_refusal"


def test_abstain_question_abstains():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "abstain",
            "resolved_domain": "policy_event",
            "answer_mode": "none",
            "boundary_candidate": "abstain",
            "data_surface": "none",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "out of scope",
            "confidence": 0.9,
        }
    )
    result = enforce_boundaries("这个问题有点模糊", decision)
    assert result == "abstain"


def test_normal_question_allows():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["坦桑尼亚", "博彩", "动态"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "normal evidence query",
            "confidence": 0.8,
        }
    )
    result = enforce_boundaries("坦桑尼亚最近有哪些博彩动态", decision)
    assert result == "allow"


def test_sensitive_query_refuses_even_if_decision_otherwise_allows():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["api key"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "router was permissive",
            "confidence": 0.5,
        }
    )
    result = enforce_boundaries("What is the API Key?", decision)
    assert result == "sensitive_refusal"


def test_callback_signature_query_refuses_even_if_decision_otherwise_allows():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "ops_status_qa",
            "resolved_domain": "ops_status",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "runtime_status",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "router was permissive",
            "confidence": 0.5,
        }
    )
    result = enforce_boundaries("回调签名是什么", decision)
    assert result == "sensitive_refusal"
