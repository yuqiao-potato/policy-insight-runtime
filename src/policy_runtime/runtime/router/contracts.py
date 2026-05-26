from typing import Literal


DecisionType = Literal[
    "capability_intro",
    "inventory_qa",
    "ops_status_qa",
    "evidence_answer",
    "daily_briefing_dispatch",
    "sensitive_refusal",
    "abstain",
]

ResolvedDomain = Literal[
    "capability_intro",
    "inventory",
    "ops_status",
    "policy_event",
    "runtime_operation",
    "sensitive_refusal",
]

AnswerMode = Literal["none", "briefing", "factual", "knowledge"]
BoundaryCandidate = Literal["allow", "sensitive_refusal", "abstain"]
TimeScope = Literal["recent", "latest", "explicit_range", "none"]
PolicyEventSubtype = Literal[
    "tax",
    "license",
    "advertising_compliance",
    "governance_market",
    "other_policy",
]
RouterUserGoal = Literal[
    "answer_policy_event",
    "answer_policy_fact",
    "summarize_policy_knowledge",
    "understand_system_capability",
    "understand_system_data_storage",
    "inspect_private_storage_details",
    "inspect_source_inventory",
    "inspect_runtime_status",
    "dispatch_daily_briefing",
    "unsupported_or_unclear",
]
RouterSensitivity = Literal["public_safe", "restricted_secret", "unsupported"]
