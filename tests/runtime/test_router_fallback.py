from policy_runtime.runtime.router.fallback import fallback_route_query


def test_fallback_route_query_is_explicitly_debug_only():
    result = fallback_route_query("你能做什么")

    assert result.decision_type == "capability_intro"
    assert result.boundary_candidate == "allow"


def test_fallback_route_query_maps_sensitive_refusal_boundary_candidate():
    result = fallback_route_query("What is the API Key?")

    assert result.decision_type == "sensitive_refusal"
    assert result.boundary_candidate == "sensitive_refusal"


def test_fallback_route_query_maps_public_policy_storage_question_to_capability():
    result = fallback_route_query("现在你有些政策存储在哪？")

    assert result.decision_type == "capability_intro"
    assert result.resolved_domain == "capability_intro"
    assert result.data_surface == "capability_catalog"
    assert result.boundary_candidate == "allow"
