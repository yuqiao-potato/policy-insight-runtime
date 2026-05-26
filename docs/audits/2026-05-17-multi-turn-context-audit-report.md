# Multi-Turn Context Audit Report

**Date:** 2026-05-17  
**Scope:** Multi-turn only  
**Method:** 10 multi-turn cases, 24 turns total, executed through `run_query(query, thread_id=<same thread>, channel_type="audit_multi_turn")`.

## Executive Summary

- Multi-turn behavior is **not yet reliable**.
- The trace currently overstates context usage: `24/24` turns report `context_used=true`, but the runtime does **not** actually carry enough structured focus to support that claim.
- The dominant failure mode is not wild hallucination. It is more specific:
  - follow-up turns are marked as contextual
  - but referent resolution is weak or absent
  - so the system often falls back, abstains, or answers a new question without correctly grounding “这条 / 这个 / 再提炼一下” in the prior turn

## Quantitative Snapshot

- Cases: `10`
- Total turns: `24`
- Follow-up turns: `14`
- Turns with `context_used=true`: `24`
- Errors: `0`

Interpretation:

- `context_used` is currently not a trustworthy indicator of real context inheritance
- it mostly means “this turn had a thread_id / follow-up shape”, not “the runtime resolved prior focus correctly”

## Primary Finding

### `context_used` is semantically overstated

Observed behavior:

- every audited turn reported `context_used=true`
- even turn 1 in every case reported contextual usage
- many follow-up turns then failed to resolve obvious referents

Root cause:

- [`run_query`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/control_plane/service.py:15) passes `thread_id` into conversation state as `reply_to_id`
- [`resolve_conversation_state`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/conversation/service.py:1) treats any `reply_to_id` as follow-up
- [`build_trace`](/Users/yuqiao/policy-insight-runtime/src/policy_runtime/runtime/trace/service.py:1) sets `context_used` directly from that boolean
- there is no real structured carryover of prior `domain / focus_type / focus_id / country / answer_mode`

Product risk:

- logs and traces currently make multi-turn performance look stronger than it is
- this can mislead debugging, UAT interpretation, and release readiness decisions

## Detailed Findings

### High Severity

#### 1. Same-topic follow-up often fails because prior focus is not carried

Case: `MT001`

- Turn 1: `坦桑尼亚最近有哪些博彩动态` succeeds with citation
- Turn 2: `这条动态的核心事实是什么` falls to factual evidence insufficiency
- Turn 3: `根据这条动态，可以归纳出什么知识结论` falls to knowledge evidence insufficiency

Symptom:

- obvious same-item follow-up is not anchored to the event returned in turn 1

Root cause:

- the prior event id is not persisted as structured follow-up focus

Risk if unfixed:

- users will feel the bot “forgets what it just said” even inside a reply thread

#### 2. Ambiguous pronoun follow-up does not resolve safely or helpfully

Cases:

- `MT002` turn 2: `这个说明了什么`
- `MT008` turn 2: `这条是谁发的`
- `MT008` turn 3: `再说核心事实`

Observed behavior:

- runtime abstains instead of resolving the earlier cited item

Assessment:

- abstain is safer than guessing
- but current experience is still not usable for threaded follow-up

#### 3. Cross-domain pronoun follow-up can drift into unrelated country/news answers

Case: `MT006`

- Turn 1: `当前运行状态正常吗`
- Turn 2: `这个国家最近有什么新闻`

Observed behavior:

- runtime answered with a Kenya policy-news result

Why this is bad:

- there was no country in turn 1
- “这个国家” had no valid referent
- the correct behavior should have been abstain or clarification

Root cause:

- follow-up flag exists
- referent validation does not

Risk if unfixed:

- users can get confident but ungrounded follow-up answers

### Medium Severity

#### 4. Country switch recovery works only when the user re-specifies the country explicitly

Case: `MT007`

- `坦桑尼亚最近有哪些博彩动态`
- `乌干达最近呢`
- `根据乌干达这条，可以归纳出什么知识结论`

Observed behavior:

- this sequence works reasonably well

Interpretation:

- explicit entities in the query rescue the current system
- this is not true multi-turn understanding
- it is essentially single-turn re-resolution each time

#### 5. Inventory-to-evidence and capability-to-live transitions are only partially usable

Cases:

- `MT004`
- `MT005`

Observed behavior:

- once the second turn contains enough explicit scope, runtime can move to evidence path
- but if the follow-up depends on inherited object resolution, answers degrade quickly

#### 6. Compound follow-up still does not compose prior context with new requested domain

Case: `MT010`

- Turn 1: Kenya briefing works
- Turn 2: `把监管机构也告诉我`

Observed behavior:

- inventory branch asks for country clarification
- even though the previous turn clearly established Kenya

Root cause:

- no country/focus inheritance into inventory follow-up execution

## Representative Case Outcomes

### Best Case

- `MT007`
  - explicit country restatement on follow-up
  - runtime behaves acceptably

### Honest but Weak

- `MT002`
  - ambiguous pronoun follow-up abstains instead of guessing

### Most Concerning

- `MT006`
  - cross-domain pronoun follow-up answered with an ungrounded Kenya result

## Overall Verdict

- Multi-turn is currently **trace-positive but context-light**.
- If the user repeats the country/entity explicitly, results can be acceptable.
- If the user uses natural threaded follow-up language like `这条` `这个` `那最近呢` `再说核心事实`, the runtime is not yet dependable.

In short:

- current system supports **thread continuity markers**
- it does **not** yet support robust **referent grounding**

## Exact Remediation

1. Stop equating `has thread_id` with `context_used=true`
2. Persist structured follow-up state after answer generation:
   - `resolved_domain`
   - `answer_mode`
   - `country_scope`
   - `top_event_id`
   - `top_source_url`
   - `focus_type`
3. On follow-up turns, resolve pronouns only against structured state, never against free-text answer strings
4. If no unique structured referent exists, abstain or ask for clarification
5. Make inventory follow-ups inherit country when prior turn established it clearly
