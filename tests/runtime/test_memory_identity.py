from policy_runtime.domains.memory.service import build_memory_identity


def test_memory_identity_uses_domain_and_mode_not_skill_name():
    identity = build_memory_identity("policy_event", "briefing", "TZ")

    assert identity == "policy_event:briefing:TZ"


def test_memory_identity_defaults_answer_mode_and_country():
    identity = build_memory_identity(resolved_domain="policy_event")

    assert identity == "policy_event:none:global"
