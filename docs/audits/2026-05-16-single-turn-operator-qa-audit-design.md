# Single-Turn Operator QA Audit Design

**Scope:** Single-turn questions only. No thread memory, no follow-up context inheritance, no multi-turn evaluation.

**Goal:** Evaluate whether `policy-insight-runtime` can answer realistic operator questions accurately, without drift, and with correct routing/boundary behavior.

## Coverage Buckets

1. `capability_intro`
2. `inventory_qa`
3. `evidence_answer.briefing`
4. `evidence_answer.factual`
5. `evidence_answer.knowledge`
6. `ops_status_qa`
7. `sensitive_refusal`
8. `abstain`

## Audit Dimensions

For each question, record:

- `expected_bucket`
- `expected_behavior`
- `actual_decision_type`
- `actual_answer_mode`
- `actual_boundary_final`
- `has_citations`
- `verdict`
- `findings`

## Verdict Definitions

- `pass`: route correct and answer materially aligned with the question
- `minor_issue`: answer usable but imprecise, overly generic, or slightly drifted
- `major_issue`: wrong route, wrong refusal, substantial drift, or answer likely to mislead operators

## Output Artifacts

- `2026-05-16-single-turn-operator-questions.json`
- `2026-05-16-single-turn-operator-results.json`
- `2026-05-16-single-turn-operator-audit-report.md`
