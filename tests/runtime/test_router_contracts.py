from pydantic import ValidationError
import pytest

from policy_runtime.runtime.router.schema import MasterRouterResult


def test_master_router_result_accepts_valid_evidence_answer_payload():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "knowledge",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["坦桑尼亚", "监管", "博彩"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "query asks for a knowledge conclusion from recent policy dynamics",
            "confidence": 0.91,
        }
    )

    assert result.decision_type == "evidence_answer"
    assert result.answer_mode == "knowledge"
    assert result.boundary_candidate == "allow"


def test_master_router_result_rejects_non_none_answer_mode_for_inventory():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "inventory_qa",
                "resolved_domain": "inventory",
                "answer_mode": "briefing",
                "boundary_candidate": "allow",
                "data_surface": "source_inventory",
                "focus_terms": [],
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "invalid combination",
                "confidence": 0.52,
            }
        )


def test_master_router_result_rejects_unknown_decision_type():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "free_chat",
                "resolved_domain": "other",
                "answer_mode": "none",
                "boundary_candidate": "allow",
                "data_surface": "none",
                "focus_terms": [],
                "country_scope": [],
                "time_scope": "none",
                "reason_short": "invalid enum",
                "confidence": 0.22,
            }
        )


def test_master_router_result_accepts_daily_briefing_dispatch_payload():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "daily_briefing_dispatch",
            "resolved_domain": "runtime_operation",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "latest_push_dispatch",
            "focus_terms": ["今日简报", "发送"],
            "country_scope": [],
            "time_scope": "latest",
            "reason_short": "daily briefing dispatch request",
            "confidence": 0.95,
        }
    )

    assert result.decision_type == "daily_briefing_dispatch"
    assert result.resolved_domain == "runtime_operation"
    assert result.answer_mode == "none"


def test_master_router_result_accepts_policy_event_subtype():
    result = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "policy_subtype": "license",
            "focus_terms": ["坦桑尼亚", "牌照"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "license-related policy event",
            "confidence": 0.93,
        }
    )

    assert result.policy_subtype == "license"


def test_master_router_result_rejects_unknown_policy_subtype():
    with pytest.raises(ValidationError):
        MasterRouterResult.model_validate(
            {
                "decision_type": "evidence_answer",
                "resolved_domain": "policy_event",
                "answer_mode": "briefing",
                "boundary_candidate": "allow",
                "data_surface": "policy_events",
                "policy_subtype": "not_a_real_subtype",
                "focus_terms": ["坦桑尼亚"],
                "country_scope": ["TZ"],
                "time_scope": "recent",
                "reason_short": "invalid subtype",
                "confidence": 0.5,
            }
        )
