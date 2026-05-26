# Runtime Bitable Five-Table Convergence Design

## Goal

Unify the current mixed Feishu Bitable workspace into one product-consistent five-table system that matches the current `policy-insight-runtime` agent goals.

The target user-visible Bitable surfaces should be:

- `技术同步表`
- `运营事件看板`
- `强通知运营看板`
- `签收明细表`
- `事件时间线`

At the same time, the runtime must stop exposing duplicate `policy_runtime_*` placeholder tables as if they were a second active workspace model.

## Problem

The current workspace contains two overlapping table systems:

### System A: old multitable workspace that still carries live business data

- `Table`
- `运营事件看板`
- `强通知运营看板`
- `事件时间线`
- `签收明细表` was designed but is not visible as an actively used surface in the current workspace snapshot

### System B: runtime-owned placeholder tables

- `policy_runtime_event_board`
- `policy_runtime_important_notification_board`
- `policy_runtime_receipt_detail`
- `policy_runtime_event_timeline`

This creates four concrete issues:

1. users see duplicate concepts in one workspace
2. live business data still mainly sits in old-project tables, not runtime tables
3. runtime tables are too thin to satisfy product requirements
4. some old tables still expose technical pipeline detail that should not be visible in business-facing views

## Live Audit Summary

### 1. `Table`

Observed role:

- legacy technical sync table
- stores event snapshot fields such as `current_state`, `impact_rating`, `validation_status`, `notification_status`, `receipt_*`

Observed fit:

- useful for engineering and debugging
- naming is poor for the current product
- still carries older approval-era fields and mixed technical baggage

Decision:

- keep the technical-sync responsibility
- do not keep the public-facing name `Table`
- converge to a runtime-supported `技术同步表`

### 2. `运营事件看板`

Observed role:

- old operations board
- currently holds 121 rows of live business data

Observed fit problems:

- still exposes `处理状态` with internal values such as `pending_analysis`, `analyzing_t1`, `validating`, `needs_reanalysis`
- still includes technical linkage fields such as `事件关联键`
- includes lower-signal rows that are not always suitable for management-facing market intelligence consumption

Decision:

- keep as one of the final five tables
- redefine it as a clean operations projection
- remove technical-state semantics from its contract

### 3. `强通知运营看板`

Observed role:

- event-level strong-notification closure board
- currently holds 17 rows

Observed fit:

- schema is close to product intent
- `处理状态` is already narrowed to `已通知 / 待签收 / 已签收`
- still depends on old-project sync path today

Decision:

- keep as one of the final five tables
- preserve its three-state semantics
- tighten event-entry threshold so only truly important notifications appear

### 4. `事件时间线`

Observed role:

- detailed audit trail
- currently stores full transition history including `pending_analysis`, `analyzing_t1`, `approval`, `knowledge_conflict`, `notification`, `receipt`

Observed fit:

- valid and useful as an internal audit surface
- too technical for non-engineering users, but that is acceptable because this table is not meant to be a simplified business board

Decision:

- keep as one of the final five tables
- explicitly position it as an internal audit surface, not a management board

### 5. `policy_runtime_event_board`

Observed role:

- runtime placeholder event board
- currently empty

Observed fit problems:

- fields are too thin: only `event_id`, `event_title`, `country`, `summary`, `updated_at`
- cannot replace the required operations board

Decision:

- do not keep as a visible final business table
- either repurpose into the final Chinese-named target or retire/archive it

### 6. `policy_runtime_important_notification_board`

Observed role:

- runtime placeholder notification board
- currently empty

Observed fit problems:

- too thin for the required strong-notification board
- not actually carrying live event-level notification data

Decision:

- do not keep as a visible final business table
- replace with the full `强通知运营看板` contract

### 7. `policy_runtime_receipt_detail`

Observed role:

- runtime placeholder receipt-detail board
- currently empty

Observed fit problems:

- misses recipient-facing operational fields such as `事件标题`, `国家/地区`, `影响等级`, `送达时间`, `签收时间`
- therefore cannot serve people-tracking execution use cases

Decision:

- do not keep as-is
- replace with the full `签收明细表` contract

### 8. `policy_runtime_event_timeline`

Observed role:

- runtime placeholder timeline board
- currently only contains smoke-validation rows for bitable sync checks

Observed fit problems:

- not a business timeline
- not the same thing as the real audit timeline expected by product

Decision:

- do not keep as a user-visible final table
- either retire it or reserve it strictly for runtime smoke validation, but not as a product surface

## Product Target

The current agent should expose exactly five user-meaningful Bitable tables:

1. `技术同步表`
2. `运营事件看板`
3. `强通知运营看板`
4. `签收明细表`
5. `事件时间线`

These five tables should be treated as:

- product-owned derived views
- rebuildable from PostgreSQL
- aligned to one runtime-controlled data contract

## Design Principles

1. PostgreSQL remains the only source of truth.
2. Bitable tables are derived projections, never the primary truth source.
3. Business-facing tables must not leak internal pipeline-stage vocabulary.
4. Runtime must own one final table system, not coexist indefinitely with a duplicate placeholder system.
5. Migration should prefer compatibility and visibility control first, destructive cleanup second.

## Final Table Responsibilities

### Table 1: `技术同步表`

Purpose:

- runtime/debugging projection
- engineering and operations escalation surface

Should answer:

- current event state
- validation and notification facts
- receipt aggregate facts
- technical or governance context needed for troubleshooting

Should keep:

- event snapshot and lifecycle facts
- receipt counters
- notification facts
- any technical status needed for runtime debugging

Should not be treated as:

- a management board
- the default table for non-technical stakeholders

### Table 2: `运营事件看板`

Purpose:

- management and operations event overview
- market-facing policy/event board

Should answer:

- what happened
- in which country
- what policy category it belongs to
- how important it is
- whether notification/receipt/review follow-up remains pending

Should keep:

- `事件ID`
- `事件标题`
- `国家/地区`
- `政策类型`
- `影响等级`
- `日期`
- `发布机构`
- `摘要`
- `业务洞察`
- `来源数`
- `签收状态`
- `复核状态`
- `更新时间`

Should not keep in final contract:

- `处理状态` as pipeline-state vocabulary
- `知识状态`
- `事件关联键`

### Table 3: `强通知运营看板`

Purpose:

- event-level strong-notification closure board

Should answer:

- which important events entered strong-notification flow
- which are fully signed
- which are still pending acknowledgement

Required status contract:

- `已通知`
- `待签收`
- `已签收`

Should keep:

- event-level board status
- receipt aggregate counts
- last notification time
- full receipt-confirmed time

Should not include:

- technical analysis stages
- unrelated review/debug workflow detail

### Table 4: `签收明细表`

Purpose:

- recipient-level execution board

Should answer:

- who has not signed
- which event is blocked on which recipient
- which private follow-up rows remain pending

Required row model:

- one `NotificationReceipt` per row

Required fields:

- `回执ID`
- `事件ID`
- `事件标题`
- `国家/地区`
- `影响等级`
- `通知ID`
- `通知类型`
- `接收人`
- `接收人类型`
- `签收状态`
- `消息ID`
- `送达时间`
- `签收时间`
- `最近更新时间`

### Table 5: `事件时间线`

Purpose:

- full audit trail

Should answer:

- how an event moved through source, analysis, validation, notification, receipt, review, and knowledge stages

Can keep technical detail:

- stage names
- state transitions
- actors
- extended metadata

This is acceptable because the table is explicitly an audit surface.

## Runtime Ownership Boundary

The runtime should own the final five-table contract, but it should not preserve the current minimal `policy_runtime_*` schemas as the long-term product identity.

That means:

1. runtime may reuse stable old-table responsibilities
2. runtime should absorb the old multitable business contract
3. runtime should stop presenting the placeholder four-table set as the target state

In practice, “runtime-owned” means:

- runtime controls schema contract
- runtime controls sync logic
- runtime controls rebuild path
- runtime controls visible naming and final business semantics

It does not require preserving the current placeholder table names.

## Migration Options Considered

### A. Keep both systems and document the difference

Pros:

- lowest short-term engineering effort

Cons:

- permanent user confusion
- duplicate semantics in one workspace
- runtime never truly becomes the sole visible control plane

Rejected.

### B. Make runtime placeholders richer and migrate users later

Pros:

- preserves the current runtime namespace

Cons:

- still leaves duplicate table systems during rollout
- requires extra transition complexity
- does not solve immediate workspace clutter

Rejected.

### C. Converge runtime onto the final five-table product contract

Pros:

- matches product requirements
- removes duplicate visible systems
- aligns runtime ownership with business semantics

Cons:

- requires a controlled schema and sync migration

Chosen approach.

## Chosen Approach

Use approach C:

- converge to one visible five-table system
- treat the old live tables as the initial migration substrate where useful
- upgrade runtime adapters to own the final contract
- hide or archive the placeholder `policy_runtime_*` tables once the final contract is live

## Migration Strategy

### Phase 1: Contract convergence

Goals:

- define one runtime-owned five-table schema contract
- map each final table to its required fields and semantics
- remove placeholder-table assumptions from runtime docs and answers

No destructive workspace cleanup yet.

### Phase 2: Sync-path convergence

Goals:

- runtime bitable adapters support all five final tables
- runtime can write the same business-level content currently expected from old tables
- strong-notification and receipt-detail paths are first-class runtime surfaces

Compatibility rule:

- during this phase, existing live old tables may continue to serve as visible surfaces
- runtime placeholder tables should not be treated as user-facing surfaces

### Phase 3: Data rebuild and visibility cleanup

Goals:

- rebuild final tables from PostgreSQL
- verify row counts and sample records
- archive/hide the placeholder `policy_runtime_*` tables
- rename or standardize visible table names to the final Chinese contract

### Phase 4: Optional physical cleanup

After stability:

- remove deprecated fields from the final visible boards
- retire any dormant duplicate tables that are no longer needed

This phase should not block launch if visibility and routing are already clean.

## Required Runtime Changes

### Bitable schema layer

The runtime Bitable schema service must:

- support all five final tables
- allow Chinese business-facing names as the primary visible names
- define richer field contracts for event board, strong-notification board, and receipt detail

### Bitable sync layer

The runtime sync layer must:

- sync event snapshots to `技术同步表`
- sync business projections to `运营事件看板`
- sync only important-notification events to `强通知运营看板`
- sync one receipt row per required recipient to `签收明细表`
- sync transitions and operational audit nodes to `事件时间线`

### Capability / docs layer

Any answer that returns Bitable links should return only the final five-table system.

It should no longer imply that `policy_runtime_*` tables are the product-facing destination.

## Acceptance Criteria

The convergence is complete when:

1. the visible workspace presents one coherent five-table system
2. `运营事件看板` no longer exposes pipeline-state `处理状态`
3. `强通知运营看板` only uses `已通知 / 待签收 / 已签收`
4. `签收明细表` contains one row per recipient receipt
5. `事件时间线` continues to preserve audit detail
6. runtime-owned sync paths, not old-project side paths, are responsible for keeping these tables current
7. placeholder `policy_runtime_*` tables are no longer confusing visible product surfaces

## Non-Goals

This design does not require:

- changing the core event state machine
- restoring public approval workflows as a product feature
- migrating PostgreSQL truth into Bitable as a new primary database
- exposing all technical runtime detail to business users

## Rollout Recommendation

Recommended rollout order:

1. finalize the five-table contract in runtime code
2. wire runtime sync for all five tables
3. backfill/rebuild from PostgreSQL
4. hide/archive duplicate placeholder tables
5. validate with real operators in Lark

This order minimizes user confusion while preserving a safe rollback path during migration.
