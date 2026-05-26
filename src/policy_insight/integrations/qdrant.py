from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from qdrant_client import QdrantClient, models

from policy_insight.core.config import get_settings
from policy_insight.core.logging import get_logger

logger = get_logger(__name__)


def _is_local_qdrant_host(hostname: str | None) -> bool:
    normalized = str(hostname or "").strip().lower()
    return normalized in {"localhost", "127.0.0.1", "::1"}


def _validate_qdrant_transport(*, url: str, api_key: str | None) -> None:
    normalized_url = str(url or "").strip()
    normalized_api_key = str(api_key or "").strip()
    if normalized_url == "" or normalized_api_key == "":
        return
    parsed = urlparse(normalized_url)
    if parsed.scheme.lower() == "https":
        return
    if parsed.scheme.lower() == "http" and _is_local_qdrant_host(parsed.hostname):
        return
    raise ValueError("Qdrant API key requires HTTPS unless using a local loopback URL")


class PolicyQdrantClient:
    def __init__(self) -> None:
        settings = get_settings()
        _validate_qdrant_transport(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key,
        )
        self.client = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key)
        self.event_collection = settings.qdrant_event_collection
        self.article_collection = settings.qdrant_article_collection
        self.agent_memory_collection = settings.qdrant_agent_memory_collection
        self.embedding_dimensions = settings.embedding_dimensions

    def _ensure_collection(self, collection_name: str) -> None:
        if self.client.collection_exists(collection_name):
            return

        self.client.create_collection(
            collection_name=collection_name,
            vectors_config=models.VectorParams(
                size=self.embedding_dimensions,
                distance=models.Distance.COSINE,
            ),
        )
        logger.info("qdrant.collection.created", collection_name=collection_name)

    def search_candidate_events(
        self,
        vector: list[float],
        filters: dict[str, Any],
    ) -> list[dict[str, Any]]:
        self._ensure_collection(self.event_collection)

        must_conditions: list[models.FieldCondition | models.HasIdCondition] = []
        countries = [str(country) for country in filters.get("countries", []) if country]
        if countries:
            must_conditions.append(
                models.FieldCondition(
                    key="countries",
                    match=models.MatchAny(any=countries),
                )
            )

        created_after = filters.get("created_after")
        if isinstance(created_after, datetime):
            must_conditions.append(
                models.FieldCondition(
                    key="created_at",
                    range=models.DatetimeRange(gte=created_after),
                )
            )

        allowed_ids = [str(value) for value in filters.get("allowed_ids", []) if value]
        if allowed_ids:
            must_conditions.append(models.HasIdCondition(has_id=allowed_ids))

        query_filter = models.Filter(must=must_conditions) if must_conditions else None
        response = self.client.query_points(
            collection_name=self.event_collection,
            query=vector,
            query_filter=query_filter,
            limit=int(filters.get("limit", 3)),
            with_payload=True,
            with_vectors=False,
        )
        return [
            {
                "id": str(point.id),
                "score": float(point.score),
                "payload": point.payload or {},
            }
            for point in response.points
        ]

    def upsert_event_vector(
        self,
        event_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        self._ensure_collection(self.event_collection)
        self.client.upsert(
            collection_name=self.event_collection,
            points=[
                models.PointStruct(
                    id=event_id,
                    vector=vector,
                    payload=payload,
                )
            ],
            wait=True,
        )
        logger.info("qdrant.upsert_event_vector.called", event_id=event_id)

    def upsert_article_vector(
        self,
        article_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        self._ensure_collection(self.article_collection)
        self.client.upsert(
            collection_name=self.article_collection,
            points=[
                models.PointStruct(
                    id=article_id,
                    vector=vector,
                    payload=payload,
                )
            ],
            wait=True,
        )
        logger.info("qdrant.upsert_article_vector.called", article_id=article_id)

    def upsert_agent_memory_vector(
        self,
        memory_id: str,
        vector: list[float],
        payload: dict[str, Any],
    ) -> None:
        self._ensure_collection(self.agent_memory_collection)
        self.client.upsert(
            collection_name=self.agent_memory_collection,
            points=[
                models.PointStruct(
                    id=memory_id,
                    vector=vector,
                    payload=payload,
                )
            ],
            wait=True,
        )
        logger.info("qdrant.upsert_agent_memory_vector.called", memory_id=memory_id)

    def search_agent_memories(
        self,
        vector: list[float],
        filters: dict[str, Any],
    ) -> list[dict[str, Any]]:
        self._ensure_collection(self.agent_memory_collection)
        must_conditions: list[models.FieldCondition] = []
        countries = [str(country) for country in filters.get("countries", []) if country]
        if countries:
            must_conditions.append(
                models.FieldCondition(
                    key="country",
                    match=models.MatchAny(any=countries),
                )
            )
        skill_name = filters.get("skill_name")
        if skill_name:
            must_conditions.append(
                models.FieldCondition(
                    key="skill_name",
                    match=models.MatchValue(value=str(skill_name)),
                )
            )
        memory_kind = filters.get("memory_kind")
        if memory_kind:
            must_conditions.append(
                models.FieldCondition(
                    key="memory_kind",
                    match=models.MatchValue(value=str(memory_kind)),
                )
            )
        query_filter = models.Filter(must=must_conditions) if must_conditions else None
        response = self.client.query_points(
            collection_name=self.agent_memory_collection,
            query=vector,
            query_filter=query_filter,
            limit=int(filters.get("limit", 5)),
            with_payload=True,
            with_vectors=False,
        )
        return [
            {
                "id": str(point.id),
                "score": float(point.score),
                "payload": point.payload or {},
            }
            for point in response.points
        ]
