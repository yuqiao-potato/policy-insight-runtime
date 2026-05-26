from policy_runtime.domains.policy_events.followup_semantics import (
    interpret_event_followup,
)


def test_interpret_event_followup_classifies_multi_option_category_question():
    semantics = interpret_event_followup("这条和税务、牌照、广告、执法哪个更相关？")

    assert semantics.intent == "classify_event"
    assert semantics.candidate_labels == ("tax", "license", "advertising", "enforcement")


def test_interpret_event_followup_classifies_compliance_risk_without_fixed_options():
    semantics = interpret_event_followup("这条主要算哪类合规风险？")

    assert semantics.intent == "classify_event"
    assert semantics.candidate_labels == ("compliance_risk",)


def test_interpret_event_followup_classifies_market_vs_regulatory_action():
    semantics = interpret_event_followup("它更偏市场情报还是监管动作？")

    assert semantics.intent == "classify_event"
    assert semantics.candidate_labels == ("market_intelligence", "regulatory_action")


def test_interpret_event_followup_classifies_english_tax_license_options():
    semantics = interpret_event_followup("classify this one into tax/license/ads/enforcement, answer Chinese")

    assert semantics.intent == "classify_event"
    assert semantics.candidate_labels == ("tax", "license", "advertising", "enforcement")


def test_interpret_event_followup_classifies_regulatory_attribute_question():
    semantics = interpret_event_followup("这条的监管属性是什么，别只复述标题")

    assert semantics.intent == "classify_event"
