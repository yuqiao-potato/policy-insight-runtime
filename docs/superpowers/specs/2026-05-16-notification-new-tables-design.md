# Notification New Tables Design

## Summary

This design defines a runtime-owned notification data model for `policy-insight-runtime` that does not reuse the old project tables.

The goal is to support:

- group broadcast messages with no confirmation step
- private DM receipt cards only for configured important notifications
- configurable reminder and expiry for those important notifications
- replay, reminder, expiry, and diagnostics on top of the new runtime tables

## Goals

- Keep the new runtime identity intact.
- Use new runtime-owned tables for notification delivery and receipt tracking.
- Treat group messages as broadcast-only.
- Make the important-vs-broadcast-only decision configurable.
- Treat DM cards as the only confirmation path.
- Make reminder and expiry timing configurable.

## Non-Goals

- No approval workflow restoration.
- No reuse of old project notification tables as the primary data model.
- No third notification event table in the first pass.
- No template engine redesign.

## Data Model

### `notification_sends`

One row represents one logical notification dispatch.

Fields:

- `id`: UUID primary key
- `notification_id`: business notification instance id
- `notification_key`: business key such as `latest_news` or `ops_alert`
- `notification_type`: `manual`, `latest_push`, `ops_alert`, `digest`
- `requires_receipt`: whether this notification should create DM receipt cards
- `importance_reason`: why the notification was classified as important
- `title`: display title
- `body`: display body
- `body_payload_json`: serialized render payload snapshot
- `group_receive_id`: group target id
- `group_receive_id_type`: usually `chat_id`
- `group_message_id`: Feishu message id for the group broadcast
- `delivery_status`: `pending`, `sent`, `send_failed`, `cancelled`
- `receipt_status`: `not_required`, `pending`, `in_progress`, `acknowledged`, `partial_failure`, `cancelled`
- `trace_id`: runtime trace id
- `source_kind`: `api`, `worker`, `cli`, `replay`
- `source_ref`: upstream job or request id
- `sent_at`: time the group broadcast succeeded
- `acknowledged_at`: time all required receipts completed
- `last_error`: latest failure summary
- `created_at`
- `updated_at`

### `notification_receipt_states`

One row represents one recipient in one notification receipt flow.

Fields:

- `id`: UUID primary key
- `notification_send_id`: foreign key to `notification_sends.id`
- `notification_id`: business notification instance id
- `notification_key`: business key snapshot
- `user_id`: recipient id
- `user_name`: recipient name snapshot
- `receive_id_type`: `user_id` or `open_id`
- `message_id`: Feishu DM card message id
- `state`: `pending`, `reminded`, `received`, `send_failed`, `expired`, `skipped`
- `receipt_at`: confirmation time
- `remind_count`: reminder count
- `last_reminded_at`: last reminder time
- `last_error`: latest send or callback error
- `created_at`
- `updated_at`

## Status Semantics

### `delivery_status`

This tracks the group broadcast only.

- `pending`: row created, group message not sent yet
- `sent`: group message sent successfully
- `send_failed`: group message failed
- `cancelled`: notification was cancelled

Group messages do not require confirmation.

### `receipt_status`

This tracks the overall DM receipt flow.

- `not_required`: no DM receipt targets exist
- `pending`: receipt targets exist and the flow has started
- `in_progress`: at least one recipient is still waiting
- `acknowledged`: all required recipients confirmed
- `partial_failure`: at least one recipient failed or expired
- `cancelled`: receipt flow was cancelled

### `notification_receipt_states.state`

This tracks one recipient.

- `pending`: waiting for confirmation
- `reminded`: at least one reminder has been sent
- `received`: confirmation completed
- `send_failed`: DM send failed
- `expired`: TTL exceeded
- `skipped`: excluded from the receipt set

## Timing Rules

Use configuration, not hard-coded constants.

- `PI_NOTIFICATION_RECEIPT_TTL_HOURS=72`
- `PI_NOTIFICATION_RECEIPT_REMIND_INTERVAL_HOURS=24`
- `PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS=ops_alert,security_alert`

Default behavior:

- only notifications whose key matches `PI_NOTIFICATION_IMPORTANT_NOTIFICATION_KEYS` create DM receipts
- the send row persists the importance decision at creation time
- send a reminder every 24 hours for pending receipt rows
- mark unfinished receipt rows as `expired` after 72 hours
- stop reminding after expiry

## Flow

1. Create a `notification_sends` row.
2. Send the group broadcast card.
3. Update `delivery_status` to `sent` on success.
4. If the notification is important and receipt recipients exist, create `notification_receipt_states` rows.
5. Send DM receipt cards one by one.
6. Update each recipient row independently.
7. Run reminder jobs on a schedule.
8. Run expiry jobs on a schedule.
9. Aggregate `receipt_status` from child rows.

## Aggregation Rules

- `acknowledged`: every non-`skipped` recipient is `received`
- `partial_failure`: at least one recipient is `send_failed` or `expired`
- `in_progress`: at least one recipient is still `pending` or `reminded`
- `not_required`: no receipt recipients exist
- `cancelled`: receipt flow was explicitly cancelled

## Runtime Integration

- `lark ingress` stays as the transport edge.
- `notification service` owns dispatch, receipt row creation, reminder, expiry, and aggregation.
- importance classification is resolved from config at send time and persisted on the send row.
- `task` and `cli` only call the service.
- `control plane` must not absorb transport receipt logic.

## Migration Plan

1. Add Alembic migration for `notification_sends`.
2. Add Alembic migration for `notification_receipt_states`.
3. Add unique indexes:
   - `notification_sends(notification_id)`
   - `notification_receipt_states(notification_send_id, user_id)`
4. Add query indexes:
   - `notification_receipt_states(state, updated_at)`
   - `notification_sends(notification_key, created_at)`

## Tasks and Commands

- `send_runtime_notification`: manual send entry
- reminder task: resend DMs for overdue `pending` or `reminded` rows
- expiry task: mark overdue rows `expired`
- later diagnostics task: inspect stuck sends, failed DMs, and receipt lag

## Testing

- group broadcast persists a send row and does not require confirmation
- DM receipt rows are created only when recipients exist
- DM receipt rows are created only for important notifications
- receipt callback marks one recipient as `received`
- aggregation updates `receipt_status`
- reminder and expiry honor configurable timing
- failed DM delivery marks only the affected recipient row

## Open Questions

- Whether `notification_type` needs a wider enum later
- Whether reminder retry policy needs a max reminder count
- Whether replay needs its own CLI command in the first implementation pass
