from __future__ import annotations

from functools import lru_cache
from importlib import import_module
from uuid import UUID


def _to_uuid_list(values: list[str] | None) -> list[UUID] | None:
    if not values:
        return None
    normalized = [str(value or "").strip() for value in values]
    filtered = [value for value in normalized if value]
    if not filtered:
        return None
    return [UUID(value) for value in filtered]


def _result_payload(result: object) -> dict[str, object]:
    if hasattr(result, "to_dict"):
        payload = result.to_dict()
        if isinstance(payload, dict):
            return payload
    if isinstance(result, dict):
        return dict(result)
    raise TypeError(f"unsupported legacy operation result type: {type(result)!r}")


class LegacyOperationsAdapter:
    def dispatch_due_crawls(self) -> dict[str, object]:
        session_module = import_module("policy_insight.db.session")
        crawl_scheduler_module = import_module("policy_insight.services.crawl_scheduler_service")
        with session_module.SessionLocal() as session:
            result = crawl_scheduler_module.schedule_due_crawls(session)
        return _result_payload(result)

    def send_latest_push(
        self,
        *,
        chat_id: str | None = None,
        countries: list[str] | None = None,
        scan_limit: int = 500,
    ) -> dict[str, object]:
        session_module = import_module("policy_insight.db.session")
        latest_push_module = import_module("policy_insight.services.latest_news_push_service")
        enums_module = import_module("policy_insight.domain.enums")

        country_values = [str(country or "").strip().upper() for country in countries or [] if str(country or "").strip()]
        country_enums = [enums_module.CountryCode(value) for value in country_values] if country_values else None

        with session_module.SessionLocal() as session:
            result = latest_push_module.send_latest_news_push(
                session,
                countries=country_enums,
                scan_limit=scan_limit,
                chat_id=str(chat_id).strip() or None,
            )
        return _result_payload(result)

    def rebuild_knowledge(
        self,
        *,
        event_ids: list[str] | None = None,
        states: list[str] | None = None,
        limit: int = 100,
    ) -> dict[str, object]:
        session_module = import_module("policy_insight.db.session")
        knowledge_ops_module = import_module("policy_insight.services.knowledge_ops_service")
        enums_module = import_module("policy_insight.domain.enums")

        event_uuid_list = _to_uuid_list(event_ids)
        state_values = [str(state or "").strip() for state in states or [] if str(state or "").strip()]
        event_states = [enums_module.EventState(value) for value in state_values] if state_values else None

        with session_module.SessionLocal() as session:
            result = knowledge_ops_module.rebuild_event_knowledge(
                session,
                event_ids=event_uuid_list,
                states=event_states,
                limit=limit,
            )
        return _result_payload(result)

    def replay_notifications(
        self,
        *,
        event_ids: list[str] | None = None,
        states: list[str] | None = None,
        limit: int = 50,
        preview_limit: int = 5,
    ) -> dict[str, object]:
        session_module = import_module("policy_insight.db.session")
        pipeline_ops_module = import_module("policy_insight.services.pipeline_ops_service")
        enums_module = import_module("policy_insight.domain.enums")

        event_uuid_list = _to_uuid_list(event_ids)
        state_values = [str(state or "").strip() for state in states or [] if str(state or "").strip()]
        event_states = [enums_module.EventState(value) for value in state_values] if state_values else None

        with session_module.SessionLocal() as session:
            result = pipeline_ops_module.replay_event_notifications(
                session,
                event_ids=event_uuid_list,
                states=event_states,
                limit=limit,
                preview_limit=preview_limit,
            )
        return _result_payload(result)


@lru_cache(maxsize=1)
def get_legacy_operations_adapter() -> LegacyOperationsAdapter:
    return LegacyOperationsAdapter()
