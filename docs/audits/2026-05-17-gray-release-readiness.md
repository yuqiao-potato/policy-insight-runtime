# 2026-05-17 gray-release readiness

## Scope

This gray-release package is for the new `policy-insight-runtime` control plane, not the legacy runtime identity.

Supported operator-facing paths in scope:

- group Q&A
- private Q&A
- sensitive refusal
- capability / inventory / ops / evidence-answer routing
- runtime-owned Bitable adapter provisioning and sync entrypoints
- runtime-native crawl evidence flow for RSS, crawler-web, and API sources

## Release Criteria

- `POST /lark/events` can receive eligible group and private messages and route them through the LLM master-router path.
- `/health/ready` reports database readiness, Lark ingress readiness, router LLM readiness, scheduler visibility, supported ingress modes, and Bitable config visibility.
- `/version` exposes stable runtime identity metadata for diagnostics.
- group notification, DM receipt, latest push, and runtime Bitable sync entrypoints are callable from CLI and worker surfaces.
- generated latest push now uses runtime-owned data retrieval and runtime notification delivery instead of the legacy latest-push adapter path.
- runtime-owned Bitable workspace provisioning and record sync have been live-validated against the configured app token path; deployment still needs formal runtime env injection of `PI_LARK_BITABLE_APP_TOKEN`.
- runtime-native crawling has passed live multi-source regression across RSS, crawler/web, and API providers into runtime-owned crawl, raw, and article tables.
- recent/latest queries only use real `published_at` values plus `is_relevant = true`.
- homepage and list-page content no longer enters publishable article sets.
- diagnostics can explain why an item was accepted or rejected with readable `reason_codes` and `time_semantics`.
- sensitive requests continue to refuse instead of leaking technical details.

## Live Validation Snapshot

- direct or site-backed RSS validation succeeded on `SiGMA News`, `Parliament of Kenya`, `National Lotteries and Gaming Regulatory Board`, `Lagos State Lotteries and Gaming Authority`, and `Premium Times Nigeria`.
- query-backed RSS validation succeeded on `Kenya Revenue Authority`, `Tanzania Revenue Authority`, and `Parliament of Uganda`; these runtime seeds currently resolve through Google News RSS query feeds and still produced runtime-owned article rows successfully.
- crawler/web validation succeeded on `Gaming Board of Tanzania`, `The Citizen Tanzania`, and `Africanews`.
- crawler/web validation also succeeded on `Betting Control and Licensing Board`, `FCT Lottery Regulatory Office`, `National Assembly of Nigeria`, and `The Guardian Nigeria` after disabling host environment network inheritance in the runtime crawler HTTP client.
- API validation succeeded on `NewsAPI Nigeria Gambling Monitor`, `GNews Nigeria Gambling Monitor`, and `MediaStack Nigeria Gambling Monitor`.
- Bing News provider routing is structurally fixed in runtime code, but live validation is still blocked by missing or invalid `PI_BING_NEWS_API_KEY` and currently returns `401 PermissionDenied`.
- PDF crawl support remains implemented but unvalidated in live runtime because the current runtime source seed contains no `pdf` sources.

## Remaining Launch Blockers

- generated latest push is no longer a blocker; runtime-owned retrieval and runtime notification delivery have been re-verified through `tests/runtime/test_operations_tasks.py` and `tests/runtime/test_notification_entrypoints.py`
- runtime-owned Bitable workspace provisioning has code parity, but still needs formal environment injection plus live validation with `PI_LARK_BITABLE_APP_TOKEN`
- full crawl regression still needs one clean runtime rerun after the latest source semantic and relevance-rule convergence, plus a sample-quality audit on the resulting articles
- multi-turn gray validation in real Feishu group and private-chat traffic still needs final sign-off, especially for follow-up grounding and drift control
- deployment automation and operational sign-off for `worker`, `beat`, and `lark-long` are still pending
- Bing News live validation remains blocked by missing or invalid `PI_BING_NEWS_API_KEY`
- PDF crawl live validation is still pending because no seeded runtime `pdf` sources exist yet

## non-goals

- approval restoration
- old skill-registry runtime behavior
- full legacy repair/replay parity
- operator-facing guarantees for dormant legacy tables

## Decision

The runtime is safe for gray-release only when the above criteria are met and the remaining non-goals are understood by operators before rollout.
The crawl path is now evidence-driven for RSS, crawler-web, and API inputs, and the publishable set is limited to real published articles that relevance diagnostics mark as relevant.
