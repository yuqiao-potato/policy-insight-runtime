# 2026-05-17 cutover gates

## Release gates

- rollback path is documented and tested against the old deployment target
- adapter dependencies on the legacy substrate are known, reachable, and monitored
- group Q&A, private Q&A, group notification, DM receipt, latest push, and readiness diagnostics have operator sign-off
- runtime-owned Bitable adapter provisioning succeeds in the target environment
- generated latest push uses the runtime-owned notification path and no longer depends on the legacy latest-push service
- runtime-owned Bitable sync accepts both service-native datetime values and CLI/file string timestamps for date fields
- runtime-native crawl execution can fetch and persist representative real RSS, crawler/web, and API sources end-to-end into runtime-owned crawl/raw/article tables
- recent/latest read paths only consume rows with real `published_at` values and `is_relevant = true`
- homepage and list-page responses are excluded from publishable article sets
- relevance diagnostics are available to explain accept/reject decisions with readable `reason_codes` and `time_semantics`

## Blockers

- latest-push de-legacy is closed; generated latest push now runs on runtime-owned retrieval plus runtime notification delivery and is no longer a cutover blocker
- missing database connectivity
- missing router LLM credentials
- broken Lark ingress verification
- no rollback confirmation for the release window
- formal runtime deployment env still needs `PI_LARK_BITABLE_APP_TOKEN` injected instead of relying on old-project manual export
- full crawl regression still needs one clean rerun after the runtime-native source semantic and relevance-rule convergence changes
- multi-turn gray validation is still pending in real Feishu group and private-chat traffic
- final deployment automation and observable startup verification for `worker` / `beat` / `lark-long` are still pending
- `PI_BING_NEWS_API_KEY` is still unavailable or invalid, so Bing News live provider validation remains blocked with `401 PermissionDenied`
- PDF crawl has not been live-validated yet because the current runtime source seed contains no `pdf` sources

## Cutover Notes

The crawl cutover can proceed once the live RSS, crawler-web, and API evidence flow is stable and the runtime read path is confirmed to ignore homepage/list-page noise.
Recent and latest delivery should only reflect real published articles that remain relevant after diagnostics are evaluated.
