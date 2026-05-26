# Runtime Slice

This document describes the current supported runtime slice in `policy-insight-runtime`. It is intentionally narrow: the runtime routes a small set of public-safe question types through an `LLM master-router -> runtime hard boundary -> executor` control plane and stops at a hard boundary for unsupported or sensitive requests.

## Supported Slice

The current slice supports four answer paths plus two hard-stop paths:

- `sensitive_refusal`: hard boundary for sensitive technical details such as secrets, tokens, prompts, or database connection information
- `abstain`: hard boundary when the runtime cannot answer from a safe and explicit evidence path
- `capability_intro`: static direct answer for safe capability-introduction questions
- `inventory_qa`: tool-first QA over the source and regulator inventory
- `ops_status_qa`: public-safe direct answer for runtime and source-status questions
- `evidence_answer`: unified evidence-answer pipeline for policy-event questions

All supported Q&A traffic now enters the same top-level control path:

`ingress -> LLM master-router -> structured route -> runtime hard boundary -> executor -> answer`

## Current Cut Boundary

The runtime cut is intentionally conservative:

- Sensitive technical detail requests do not enter the answer pipeline; they return a refusal immediately.
- Questions outside the supported public-safe slice do not fall back to legacy agent behavior; they abstain.
- Capability and ops questions return bounded direct answers instead of invoking a broader workflow layer.
- Inventory questions stay on the inventory surface rather than being mixed with event-briefing logic.
- Policy-event questions use a single evidence-answer path with answer modes, rather than separate legacy flows.

## Router Identity

The runtime no longer treats keyword rules as the primary intent understanding layer.

- Ingress only normalizes callback payloads, dedupes messages, extracts text, and determines whether the message is eligible to enter the runtime.
- The first business understanding step is the `LLM master-router`, which outputs a strict structured routing result.
- Runtime validation and hard boundary enforcement still retain the final safety decision, including `sensitive_refusal` and `abstain`.
- A rule-based classifier may still be used as a controlled fallback when the router LLM is unavailable or returns an invalid payload, but it is not the target architecture or default identity.

## Evidence-Answer Modes

The unified evidence-answer pipeline currently supports:

- `briefing`: concise evidence-backed briefing output
- `factual`: evidence-backed core facts output
- `knowledge`: evidence-backed synthesized knowledge output

All three modes share the same high-level runtime path: retrieve candidates, rank, slice, and synthesize with citations.

## Not Yet Migrated

The following areas are not part of the current runtime slice:

- approval-driven workflows
- legacy skill registry APIs

The runtime now includes runtime-owned Bitable adapters for event board, important-notification board, receipt detail, and event timeline synchronization, but broader downstream orchestration and historical repair flows are still out of scope.

Those behaviors should be treated as out of scope for the current runtime until they are explicitly reintroduced behind the new `LLM master-router` architecture.
