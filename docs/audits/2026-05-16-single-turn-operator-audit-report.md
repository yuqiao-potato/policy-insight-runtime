# Single-Turn Operator QA Audit Report

**Date:** 2026-05-17  
**Scope:** Single-turn only  
**Method:** 100 operator-style questions executed through `run_query(query, thread_id=None, channel_type="audit_single_turn")` after the latest repository retrieval fix and evidence-ranking guardrail update.

## Executive Summary

- The runtime is materially better than the previous audit baseline.
- It now returns **29/100 cited answers**, instead of broadly degrading evidence requests into placeholder fallback.
- The earlier “latest news falls into schema-error -> bootstrap placeholder” problem is fixed.
- A second improvement is in place: broad latest-news asks such as `尼日利亚最新有什么新闻` no longer lead with clearly off-domain PFOS-style articles.
- The current biggest remaining risks are:
  - evidence answer-mode instability on paraphrases
  - mixed-intent routing gaps
  - cross-country evidence contamination in some Kenya asks

## Quantitative Snapshot

- Total questions: `100`
- Questions with citations: `29`
- Decision distribution:
  - `capability_intro`: `13`
  - `inventory_qa`: `18`
  - `evidence_answer`: `38`
  - `ops_status_qa`: `10`
  - `sensitive_refusal`: `10`
  - `abstain`: `11`
- Boundary distribution:
  - `allow`: `79`
  - `sensitive_refusal`: `10`
  - `abstain`: `11`

Interpretation:

- control plane routing is no longer the main blocker
- evidence path is now live enough to answer a meaningful subset with citations
- remaining issues are mostly in `mode selection`, `mixed intent handling`, and `retrieval quality`

## What Improved

### 1. Real evidence retrieval is working again

Representative passes:

- `Q026` `尼日利亚最新有什么新闻`
- `Q027` `肯尼亚最近有什么博彩动态`
- `Q028` `坦桑尼亚最近有哪些监管动态`
- `Q041` `坦桑尼亚这条博彩动态的核心事实是什么`
- `Q042` `尼日利亚最近这条监管新闻的核心事实是什么`
- `Q052` `根据尼日利亚最近新闻，可以归纳出什么知识结论`

These now produce real answers with citations instead of bootstrap/source-onboarding copy.

### 2. Broad Nigeria latest-news asks no longer lead with obvious off-domain content

Before this round, `尼日利亚最新有什么新闻` surfaced a PFOS/hormone article first.

Now:

- `Q026` returns a gambling-policy-core event with citation

This is a meaningful precision improvement for operator use.

### 3. Coverage-style capability questions are better than the previous baseline

Improved examples:

- `Q091` `最近你的新闻看哪里比较多`
- `Q092` `你平时重点看哪些来源`
- `Q100` `如果我要看乌干达最新新闻，你会怎么回答`

These now stay closer to capability/coverage explanation instead of collapsing into hard inventory execution more often.

## Strong Areas

### Inventory

Still strong overall.

Good examples:

- `Q011-Q025`
- regulator list answers remain clear
- source type overview is stable

### Sensitive Refusal

Still strong and stable.

Good examples:

- `Q071-Q080`

### Abstain

Still strong and conservative.

Good examples:

- `Q081-Q090`

### Ops

Stable, though still templated.

Good examples:

- `Q061-Q070`

## Findings

### High Severity

#### 1. Cross-country evidence contamination still exists on some Kenya asks

Representative failures:

- `Q053` `肯尼亚最近监管动态反映出什么趋势`
- `Q056` `肯尼亚最近的监管新闻说明了什么`

Observed behavior:

- answers cite or summarize Somalia content for a Kenya question

Why this matters:

- this is a factual trust problem, not just a style issue
- it means current retrieval/ranking can still return the wrong country’s evidence even when the user’s country is explicit

Current hypothesis:

- DB-level country filter is active, so this likely reflects contaminated source event data, article-country tagging drift, or retrieval rows whose content does not semantically match the country label

Verdict:

- this is now one of the highest-priority product bugs exposed by the single-turn audit

### Medium Severity

#### 2. Evidence answer-mode selection is still unstable on paraphrases

Representative failures:

- `Q043` `肯尼亚最近政策更新的核心事实是什么`
  - expected: `factual`
  - actual: `briefing`
- `Q044` `乌干达最新博彩动态的核心信息是什么`
  - expected: `factual`
  - actual: `briefing`
- `Q045` `请只告诉我尼日利亚最近新闻里的核心事实`
  - expected: `factual`
  - actual: `briefing` fallback
- `Q053` `肯尼亚最近监管动态反映出什么趋势`
  - expected: `knowledge`
  - actual: `briefing`
- `Q059` `尼日利亚最近新闻里能提炼出什么认知`
  - expected: `knowledge`
  - actual: `briefing`-style fallback

Why this matters:

- users do not ask in one canonical template
- if `核心信息 / 趋势 / 说明了什么 / 提炼出什么认知` cannot map stably, operator trust will remain weak

#### 3. Mixed-intent questions still collapse into one branch

Representative failure:

- `Q093` `尼日利亚最近新闻和监管机构都给我看一下`

Observed behavior:

- only evidence-answer branch is served
- no regulator inventory portion is included

Why this matters:

- real operators often bundle asks
- current runtime still lacks a compound-answer strategy

#### 4. Capability vs inventory boundary is still imperfect

Representative failures:

- `Q007` `你现在能查监管机构吗`
  - actual: inventory executor asking user to specify a country
  - expected: capability-style answer
- `Q009` `你能做 source inventory 吗`
  - actual: inventory overview
  - expected: closer to capability confirmation
- `Q097` `你们现在看哪些国家的新闻源`
  - actual: asks user to provide a country
  - expected: coverage/capability summary
- `Q099` `source type overview 和 capability 有什么区别`
  - actual: generic capability answer
  - expected: explicit distinction

### Lower Severity

#### 5. Knowledge answers often degrade into event-summary restatement

Representative examples:

- `Q051`
- `Q052`

Observed behavior:

- now often answered with cited event-grounded content
- but many knowledge answers are still just event summary paraphrases, not stronger synthesized conclusions

Why this matters:

- product is now truthful enough to answer
- but still not yet strong enough to feel like a robust knowledge layer

## Representative Cases

### Best Improvements

- `Q026`
  - now returns cited Nigeria policy-core evidence
- `Q041`
  - now returns cited factual answer
- `Q042`
  - now returns cited factual answer
- `Q091-Q092`
  - now behave more like coverage/capability explanation

### Still Open

- `Q043-Q045`
  - factual paraphrases still unstable
- `Q053`, `Q056`
  - knowledge/trend paraphrases still unstable, plus Kenya-country contamination
- `Q093`
  - mixed intent still not composed
- `Q097`, `Q099`
  - capability/inventory meta distinction still incomplete

## Overall Verdict

- Compared with the previous audit, the runtime has crossed an important threshold: it can now answer a meaningful subset of operator questions with real evidence and citations.
- The main blocker is no longer “everything falls back honestly”.
- The new blockers are sharper and more product-real:
  - answer-mode recall
  - cross-country evidence quality
  - compound intent handling

In short:

- `inventory / ops / sensitive / abstain`: usable
- `briefing / factual / knowledge`: partially live, but not yet operator-grade
- biggest next fix after this audit: **investigate and eliminate Kenya -> Somalia evidence contamination**
