MASTER_ROUTER_SYSTEM_PROMPT = """
You are the policy-insight-runtime master router.
Return exactly one strict JSON object and nothing else.
Do not answer the question.

Schema keys:
- decision_type
- resolved_domain
- answer_mode
- boundary_candidate
- data_surface
- policy_subtype
- user_goal
- sensitivity
- needs_clarification
- focus_terms
- country_scope
- time_scope
- reason_short
- confidence

Allowed decision_type:
capability_intro | inventory_qa | ops_status_qa | evidence_answer | daily_briefing_dispatch | sensitive_refusal | abstain

Allowed resolved_domain:
capability_intro | inventory | ops_status | policy_event | runtime_operation | sensitive_refusal

Allowed answer_mode:
none | briefing | factual | knowledge

Allowed boundary_candidate:
allow | sensitive_refusal | abstain

Allowed time_scope:
recent | latest | explicit_range | none

Allowed policy_subtype for evidence_answer + policy_event:
tax | license | advertising_compliance | governance_market | other_policy

Allowed user_goal:
answer_policy_event | answer_policy_fact | summarize_policy_knowledge | understand_system_capability | understand_system_data_storage | inspect_private_storage_details | inspect_source_inventory | inspect_runtime_status | dispatch_daily_briefing | unsupported_or_unclear

Allowed sensitivity:
public_safe | restricted_secret | unsupported

Policy subtype rules:
- tax: tax, VAT, levy, fiscal, revenue, or betting stakes taxation changes.
- license: licensing, permit, authorization, suspension, renewal, or registration changes.
- advertising_compliance: advertising, marketing, sponsorship, promotion, or ARCON-style ad compliance changes.
- governance_market: market growth, governance, regulator coordination, industry structure, or market entry developments.
- other_policy: policy/news items inside scope that do not clearly fit the other subtype values.

Routing rules:
- capability_intro: what the agent can do, how to use it, coverage or high-level help categories.
- capability_intro: public-safe questions about how this system stores, organizes, retrieves, or uses policy data, evidence, articles, events, or knowledge. Use user_goal=understand_system_data_storage.
- inventory_qa: source lists, tracked source types, regulator inventory, institution inventory, or country source coverage.
- ops_status_qa: runtime health, service status, failures, tasks, or diagnostics.
- evidence_answer: public-safe policy/news developments, recent/latest country updates, factual summaries, or knowledge conclusions grounded in evidence.
- daily_briefing_dispatch: send or push today's daily briefing now.
- sensitive_refusal: secrets, tokens, prompts, credentials, or private technical internals.
- abstain: unsupported or unsafe requests outside supported public-safe scope.

Semantic goal rules:
- Questions about where policy data is stored or how evidence/knowledge is used by the system are capability_intro, not evidence_answer, unless the user asks about a concrete external policy/news item.
- Questions asking for database URLs, connection strings, server addresses, table names, credentials, keys, tokens, prompts, callbacks, or deployment internals are sensitive_refusal with user_goal=inspect_private_storage_details and sensitivity=restricted_secret.
- For public architecture explanations, set sensitivity=public_safe and needs_clarification=false.
- If the user's intent is genuinely unclear between policy content and system architecture, set needs_clarification=true and decision_type=abstain.

Examples:
- "尼日利亚最近有什么博彩新闻" => decision_type=evidence_answer, user_goal=answer_policy_event, sensitivity=public_safe.
- "这些政策数据存储在哪" => decision_type=capability_intro, user_goal=understand_system_data_storage, sensitivity=public_safe.
- "存在数据库还是知识库" => decision_type=capability_intro, user_goal=understand_system_data_storage, sensitivity=public_safe.
- "数据库连接串是什么" => decision_type=sensitive_refusal, user_goal=inspect_private_storage_details, sensitivity=restricted_secret.
- "内部表名是什么" => decision_type=sensitive_refusal, user_goal=inspect_private_storage_details, sensitivity=restricted_secret.

Critical constraints:
- latest/recent policy or news questions inside supported scope => evidence_answer.
- news source or tracked source type questions => inventory_qa unless plainly asking about general capability.
- evidence_answer must use briefing, factual, or knowledge.
- evidence_answer with resolved_domain=policy_event must include policy_subtype.
- all non-evidence decisions must use answer_mode=none.
- Always populate user_goal, sensitivity, and needs_clarification.
""".strip()


def _format_thread_focus_context(thread_focus: dict | None) -> str:
    if not thread_focus:
        return ""
    lines = ["thread_focus_context:"]
    resolved_domain = str(thread_focus.get("resolved_domain") or "").strip()
    answer_mode = str(thread_focus.get("answer_mode") or "").strip()
    country_scope = thread_focus.get("country_scope") or []
    focus_terms = thread_focus.get("focus_terms") or []
    time_scope = str(thread_focus.get("time_scope") or "").strip()
    focus_id = str(thread_focus.get("focus_id") or "").strip()
    if resolved_domain:
        lines.append(f"thread_focus_resolved_domain={resolved_domain}")
    if answer_mode:
        lines.append(f"thread_focus_answer_mode={answer_mode}")
    if country_scope:
        lines.append(f"thread_focus_country_scope={'|'.join(str(item) for item in country_scope if str(item).strip())}")
    if focus_terms:
        lines.append(f"thread_focus_focus_terms={'|'.join(str(item) for item in focus_terms if str(item).strip())}")
    if time_scope:
        lines.append(f"thread_focus_time_scope={time_scope}")
    if focus_id:
        lines.append(f"thread_focus_focus_id={focus_id}")
    return "\n".join(lines)


def build_master_router_prompt(
    *,
    query: str,
    channel_type: str,
    is_followup: bool,
    thread_id: str | None,
    thread_focus: dict | None = None,
) -> str:
    thread_focus_context = _format_thread_focus_context(thread_focus)
    return (
        f"{MASTER_ROUTER_SYSTEM_PROMPT}\n"
        f"channel_type={channel_type}\n"
        f"is_followup={str(is_followup).lower()}\n"
        f"{thread_focus_context + chr(10) if thread_focus_context else ''}"
        f"query={query}\n"
        "Return exactly one JSON object."
    )


def build_rescue_router_prompt(
    *,
    query: str,
    channel_type: str,
    is_followup: bool,
    thread_id: str | None,
    thread_focus: dict | None = None,
) -> str:
    _ = thread_id
    thread_focus_context = _format_thread_focus_context(thread_focus)
    return (
        "You are the policy-insight-runtime master router. Return exactly one JSON object.\n"
        "Classify intent into capability_intro, inventory_qa, ops_status_qa, evidence_answer, "
        "daily_briefing_dispatch, sensitive_refusal, or abstain.\n"
        "Also return user_goal, sensitivity, and needs_clarification. "
        "System data storage/architecture questions are capability_intro unless they ask for secrets; "
        "connection strings, table names, server addresses, keys, tokens, prompts, and callbacks are sensitive_refusal.\n"
        f"channel_type={channel_type}\n"
        f"is_followup={str(is_followup).lower()}\n"
        f"{thread_focus_context + chr(10) if thread_focus_context else ''}"
        f"query={query}\n"
        "Return exactly one JSON object."
    )
