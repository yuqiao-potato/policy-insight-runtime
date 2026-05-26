# Policy Event Intent Subtype Router Design

## Summary

- Goal: add an LLM-first policy-event subtype layer so the runtime can distinguish `tax`, `license`, `advertising_compliance`, `governance_market`, and `other_policy` without changing the existing public answer modes.
- Core idea: keep the current `intent -> boundary -> executor` control plane, but enrich `evidence_answer` with a `policy_subtype` hint that improves routing, retrieval, and traceability.
- Safety rule: this change must not affect the stable branches `sensitive_refusal`, `capability_intro`, `inventory_qa`, `ops_status_qa`, or `daily_briefing_dispatch`.

## Problem Statement

The current runtime already uses LLM-first routing for the main question flow, but the `policy_event` branch is still too coarse. A query like `尼日利亚最近有什么新闻` can land in the right top-level branch yet still produce inconsistent results because the runtime does not carry a finer policy-event intent. In practice, that means:

- tax updates, license updates, ad-compliance updates, and market-governance updates are still treated as the same evidence bucket;
- follow-up answers can drift because the runtime only knows `country_scope`, `time_scope`, and `answer_mode`;
- the existing answer templates remain correct most of the time, but the evidence selection step is too broad to consistently surface the best candidate set.

This is not a request for a new top-level executor. It is a request for a narrower intent layer inside `policy_event` so the runtime can stay LLM-first without degenerating into exhaustive rule matching.

## Scope

### In scope

- Add a `policy_subtype` field to the router contract.
- Teach the master router prompt to classify policy-event questions into one of five subtypes.
- Pass the subtype through the control plane and trace.
- Use the subtype as a soft hint for evidence retrieval and ranking.
- Ship it in shadow mode first so the runtime can compare subtype quality before any visible behavior change.

### Out of scope

- No new top-level decision type.
- No change to `briefing / factual / knowledge` answer modes.
- No change to `capability_intro`, `inventory_qa`, `ops_status_qa`, `sensitive_refusal`, or `daily_briefing_dispatch`.
- No rewrite of the evidence synthesis templates in phase 1.
- No attempt to make subtype selection a hard rule engine.

## Subtype Contract

The runtime should recognize the following subtype set:

- `tax`: VAT, levy, duty, revenue, tax law, tax change, fiscal treatment.
- `license`: license issuance, permit, authorization, suspension, renewal, registration.
- `advertising_compliance`: ad rules, promotion rules, sponsorship, marketing compliance, ARCON-style coordination.
- `governance_market`: market growth, regulator coordination, industry structure, market entry, governance framing.
- `other_policy`: any public-safe policy/news item that does not cleanly fit the above buckets.

Rules:

- `policy_subtype` only matters when `decision_type == evidence_answer` and `resolved_domain == policy_event`.
- Non-policy branches may carry the field, but it must be ignored by executors.
- Ambiguous follow-ups must not guess a subtype unless the current query still clearly refers to the same event or topic.
- The subtype is a routing hint, not a source of truth for the final answer.

## Recommended Architecture

### 1. LLM master router produces subtype

The master router prompt should ask the LLM to classify the query into `policy_subtype` whenever the route lands in `evidence_answer`. The router should continue to output the existing structured contract and simply add one more field.

### 2. Runtime validates and preserves the subtype

Runtime validation should reject invalid subtype values and preserve the subtype in trace data. If the router payload is invalid, the system should fall back to the current safe behavior rather than trying to infer a better subtype from fragile post-processing.

### 3. Evidence retrieval uses subtype as a hint

The subtype should not replace `country_scope`, `focus_terms`, or `time_scope`. Instead, retrieval and ranking can use it as a soft signal:

- `tax` prefers records whose summaries mention tax, VAT, levy, revenue, or fiscal changes;
- `license` prefers records with permit, suspension, authorization, or issuance language;
- `advertising_compliance` prefers ad-policy or promotion-compliance records;
- `governance_market` prefers market-structure or regulator-coordination records;
- `other_policy` keeps the current generic policy-event behavior.

### 4. Synthesis stays stable in phase 1

The answer templates for `briefing`, `factual`, and `knowledge` should remain the same in the first release. The subtype is used to improve which evidence gets selected, not to rewrite what the final answer format looks like.

## Rollout Plan

### Phase 1: Shadow mode

- The router emits `policy_subtype`.
- Trace records the subtype and its source.
- The executor ignores the subtype for visible behavior.
- A lightweight audit path can compare subtype output against existing answer outcomes.

This phase is the safety valve. It lets us measure whether the subtype improves evidence selection before we let it influence ranking.

### Phase 2: Soft activation

- The subtype becomes a ranking hint for evidence retrieval.
- Ranking can prefer subtype-matching candidates when multiple events are otherwise close.
- The visible answer modes and answer wording remain stable.

### Phase 3: Optional tuning

- If the shadow data shows clear wins, the subtype can later influence follow-up disambiguation more strongly.
- Any later synthesis changes must be isolated behind tests so that current accurate answers do not regress.

## Files To Change

- Modify `src/policy_runtime/runtime/router/schema.py`
- Modify `src/policy_runtime/runtime/router/prompt.py`
- Modify `src/policy_runtime/runtime/router/service.py`
- Modify `src/policy_runtime/runtime/control_plane/service.py`
- Modify `src/policy_runtime/runtime/executors/evidence_answer.py`
- Modify `src/policy_runtime/pipeline/evidence/retrieve.py`
- Modify `src/policy_runtime/pipeline/evidence/rank.py`
- Possibly modify `src/policy_runtime/pipeline/synthesis/service.py` only if phase 2 needs subtype-aware framing
- Update tests in:
  - `tests/runtime/test_router_service.py`
  - `tests/runtime/test_router_prompt.py`
  - `tests/runtime/test_control_plane.py`
  - `tests/pipeline/test_evidence_answer_pipeline.py`
  - `tests/runtime/test_intent_service.py`

## Verification Strategy

- Add a router test that checks `policy_subtype` is emitted for clear policy-event queries.
- Add a prompt test that checks subtype instructions are present in the master prompt.
- Add a control-plane test that confirms stable branches still behave the same after subtype propagation.
- Add evidence-pipeline tests for subtype-sensitive candidate selection without changing the final answer mode.
- Re-run the existing tests for the stable branches to make sure the change is additive.

## Risks

- The biggest risk is overfitting subtype rules and turning a soft hint into a brittle classifier.
- Another risk is accidentally changing the visible wording of accurate answers by letting the subtype leak into synthesis too early.
- A smaller risk is context contamination in follow-ups, where an earlier event subtype gets inherited even when the current query is vague.

## Decision

Use the LLM-first subtype layer, keep the current public answer modes intact, ship shadow first, and only let subtype influence retrieval after the audit data shows it is safe.
