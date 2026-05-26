# Policy Insight Runtime

LLM-first runtime for gambling daily briefing workflows.

This project reuses stable substrate from `policy-insight-agent`, but replaces the old skill-centric runtime with:

- LLM master-router intent understanding
- hard boundaries
- tool-first inventory answers
- unified evidence-answer pipeline

For Feishu/Lark integration:

- default China mainland domain: `PI_LARK_DOMAIN=https://open.feishu.cn`
- international Lark apps must use: `PI_LARK_DOMAIN=https://open.larksuite.com`

## Current Slice

The current `LLM master-router -> boundary -> executor` runtime slice supports:

- capability answers for safe "what can you do" questions
- inventory answers for source and regulator lookup
- public-safe ops answers for runtime status questions
- evidence-backed `briefing`, `factual`, and `knowledge` answers for policy-event queries
- hard boundary handling for sensitive refusal and abstain

See `docs/runtime-slice.md` for the exact supported cut and non-migrated areas.
