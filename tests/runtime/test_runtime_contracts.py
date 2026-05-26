import pytest
from pydantic import ValidationError

from policy_runtime.contracts.runtime import RuntimeDecision, RuntimeResult
from policy_runtime.runtime.trace.service import build_trace


def test_runtime_contract_uses_domain_identity_not_selected_skill():
    decision = RuntimeDecision(
        decision_type="evidence_answer",
        resolved_domain="policy_event",
        answer_mode="briefing",
        data_surface="policy_events",
    )
    result = RuntimeResult(
        answer="ok",
        citations=[],
        trace={"resolved_domain": "policy_event"},
    )
    assert decision.resolved_domain == "policy_event"
    assert "selected_skill" not in decision.model_dump()
    assert "selected_skill" not in result.model_dump()


def test_runtime_contract_rejects_selected_skill_field():
    with pytest.raises(ValidationError):
        RuntimeDecision(
            decision_type="evidence_answer",
            resolved_domain="policy_event",
            answer_mode="briefing",
            data_surface="policy_events",
            selected_skill="legacy_skill",
        )


def test_build_trace_returns_llm_router_trace_fields():
    decision = RuntimeDecision(
        decision_type="evidence_answer",
        resolved_domain="policy_event",
        answer_mode="briefing",
        data_surface="policy_events",
        country_scope=["TZ"],
        time_scope="recent",
    )

    assert build_trace(decision, inherited_context=True) == {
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
        "router_confidence": 0.0,
        "country_scope": ["TZ"],
        "time_scope": "recent",
        "memory_identity": None,
    }


def test_build_trace_allows_explicit_router_source_and_version():
    decision = RuntimeDecision(
        decision_type="inventory_qa",
        resolved_domain="inventory",
        answer_mode="none",
        data_surface="source_inventory",
        country_scope=["KE"],
        time_scope="none",
    )

    assert build_trace(
        decision,
        inherited_context=False,
        boundary_final="allow",
        router_source="fallback",
        router_version="fallback-rule-v1",
    ) == {
        "router_source": "fallback",
        "router_version": "fallback-rule-v1",
        "decision_type": "inventory_qa",
        "resolved_domain": "inventory",
        "answer_mode": "none",
        "presentation_mode": "inventory",
        "boundary_candidate": "allow",
        "boundary_final": "allow",
        "data_surface": "source_inventory",
        "context_used": False,
        "router_confidence": 0.0,
        "country_scope": ["KE"],
        "time_scope": "none",
        "memory_identity": None,
    }
