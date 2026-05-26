from policy_runtime.runtime.router.schema import MasterRouterResult
from policy_runtime.runtime.trace.service import build_trace


def test_trace_does_not_expose_selected_skill():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "inventory_qa",
            "resolved_domain": "inventory",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "source_inventory",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "inventory request",
            "confidence": 0.82,
        }
    )

    trace = build_trace(decision, inherited_context=False, boundary_final="allow")

    assert "selected_skill" not in trace


def test_trace_includes_llm_router_identity_fields():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "evidence_answer",
            "resolved_domain": "policy_event",
            "answer_mode": "briefing",
            "boundary_candidate": "allow",
            "data_surface": "policy_events",
            "focus_terms": ["坦桑尼亚", "博彩"],
            "country_scope": ["TZ"],
            "time_scope": "recent",
            "reason_short": "evidence request",
            "confidence": 0.91,
        }
    )

    assert build_trace(decision, inherited_context=True, boundary_final="allow") == {
        "router_source": "llm",
        "router_version": "master-router-v1",
        "decision_type": "evidence_answer",
        "resolved_domain": "policy_event",
        "answer_mode": "briefing",
        "presentation_mode": "briefing",
        "boundary_candidate": "allow",
        "boundary_final": "allow",
        "data_surface": "policy_events",
        "context_used": True,
        "router_confidence": 0.91,
        "user_goal": "unsupported_or_unclear",
        "sensitivity": "public_safe",
        "needs_clarification": False,
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "policy_subtype": None,
        "policy_subtype_source": "none",
        "memory_identity": None,
    }


def test_trace_uses_router_source_metadata_when_present():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "inventory_qa",
            "resolved_domain": "inventory",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "source_inventory",
            "focus_terms": ["数据源类型"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "guardrail corrected route",
            "confidence": 0.63,
        }
    )
    object.__setattr__(decision, "_router_source", "llm_corrected")
    object.__setattr__(decision, "_router_version", "master-router-v1+guardrail")

    assert build_trace(decision, inherited_context=False, boundary_final="allow") == {
        "router_source": "llm_corrected",
        "router_version": "master-router-v1+guardrail",
        "decision_type": "inventory_qa",
        "resolved_domain": "inventory",
        "answer_mode": "none",
        "presentation_mode": "inventory",
        "boundary_candidate": "allow",
        "boundary_final": "allow",
        "data_surface": "source_inventory",
        "context_used": False,
        "router_confidence": 0.63,
        "user_goal": "unsupported_or_unclear",
        "sensitivity": "public_safe",
        "needs_clarification": False,
        "country_scope": [],
        "time_scope": "none",
        "policy_subtype": None,
        "policy_subtype_source": "none",
        "memory_identity": None,
    }


def test_trace_uses_ops_presentation_mode_for_ops_status_decision():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "ops_status_qa",
            "resolved_domain": "ops_status",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "runtime_status",
            "focus_terms": ["状态"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "ops request",
            "confidence": 0.74,
        }
    )

    trace = build_trace(decision, inherited_context=False, boundary_final="allow")

    assert trace["presentation_mode"] == "ops"
    assert trace["country_scope"] == []
    assert trace["time_scope"] == "none"


def test_trace_uses_capability_presentation_mode_for_capability_intro_decision():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "capability_intro",
            "resolved_domain": "capability_intro",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "capability",
            "focus_terms": [],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "capability request",
            "confidence": 0.86,
        }
    )

    trace = build_trace(decision, inherited_context=False, boundary_final="allow")

    assert trace["presentation_mode"] == "capability"


def test_trace_includes_router_semantic_fields_when_present():
    decision = MasterRouterResult.model_validate(
        {
            "decision_type": "capability_intro",
            "resolved_domain": "capability_intro",
            "answer_mode": "none",
            "boundary_candidate": "allow",
            "data_surface": "capability_catalog",
            "user_goal": "understand_system_data_storage",
            "sensitivity": "public_safe",
            "needs_clarification": False,
            "focus_terms": ["政策数据", "存储"],
            "country_scope": [],
            "time_scope": "none",
            "reason_short": "system data storage request",
            "confidence": 0.86,
        }
    )

    trace = build_trace(decision, inherited_context=False, boundary_final="allow")

    assert trace["user_goal"] == "understand_system_data_storage"
    assert trace["sensitivity"] == "public_safe"
    assert trace["needs_clarification"] is False
