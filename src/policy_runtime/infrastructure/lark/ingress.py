import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from policy_runtime.infrastructure.logging import get_logger
from policy_runtime.infrastructure.redis import get_redis_client


logger = get_logger(__name__)


_MENTION_TAG_RE = re.compile(r"<at\b[^>]*>.*?</at>", re.IGNORECASE | re.DOTALL)
_LARK_INLINE_MENTION_RE = re.compile(r"@_[A-Za-z0-9_]+")
_SPACE_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\ufeff]")


def _message_mentions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    message = extract_message(payload)
    if message is None:
        return []
    mentions = message.get("mentions")
    if isinstance(mentions, list):
        return [mention for mention in mentions if isinstance(mention, dict)]
    event = payload.get("event")
    if isinstance(event, dict):
        mentions = event.get("mentions")
        if isinstance(mentions, list):
            return [mention for mention in mentions if isinstance(mention, dict)]
    return []


def _mention_tokens(payload: dict[str, Any]) -> list[str]:
    tokens: list[str] = []
    for mention in _message_mentions(payload):
        mention_id = mention.get("id")
        if isinstance(mention_id, dict):
            for field in ("open_id", "user_id", "union_id"):
                value = mention_id.get(field)
                if isinstance(value, str) and value.strip():
                    tokens.append(value.strip())
        for field in ("key", "name"):
            value = mention.get(field)
            if isinstance(value, str) and value.strip():
                tokens.append(value.strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        for candidate in (token, token.lstrip("@"), f"@{token.lstrip('@')}"):
            normalized = candidate.strip()
            if normalized and normalized not in seen:
                seen.add(normalized)
                deduped.append(normalized)
    return deduped


def _strip_leading_mentions(text: str, mention_tokens: list[str]) -> str:
    normalized = str(text or "").lstrip()
    if not normalized or not mention_tokens:
        return normalized
    while True:
        stripped = False
        for token in mention_tokens:
            if normalized.startswith(token):
                normalized = normalized[len(token):].lstrip()
                stripped = True
                break
        if not stripped:
            return normalized


def _normalize_message_text(text: str, *, mention_tokens: list[str] | None = None) -> str | None:
    raw = _ZERO_WIDTH_RE.sub("", str(text or ""))
    without_rich_mentions = _MENTION_TAG_RE.sub(" ", raw)
    without_mentions = _LARK_INLINE_MENTION_RE.sub(" ", without_rich_mentions)
    normalized = _SPACE_RE.sub(" ", without_mentions).strip()
    if normalized and mention_tokens:
        normalized = _strip_leading_mentions(normalized, mention_tokens)
    return normalized or None


def extract_event_type(payload: dict[str, Any]) -> str | None:
    header = payload.get("header")
    if isinstance(header, dict):
        event_type = header.get("event_type")
        if isinstance(event_type, str) and event_type.strip():
            return event_type.strip()
    event = payload.get("event")
    if isinstance(event, dict):
        event_type = event.get("type")
        if isinstance(event_type, str) and event_type.strip():
            return event_type.strip()
    return None


def extract_verification_token(payload: dict[str, Any]) -> str | None:
    header = payload.get("header")
    if isinstance(header, dict):
        token = header.get("token")
        if isinstance(token, str) and token.strip():
            return token.strip()
    token = payload.get("token")
    if isinstance(token, str) and token.strip():
        return token.strip()
    return None


def extract_message(payload: dict[str, Any]) -> dict[str, Any] | None:
    event = payload.get("event")
    if not isinstance(event, dict):
        return None
    message = event.get("message")
    return message if isinstance(message, dict) else None


def extract_message_text(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    mention_tokens = _mention_tokens(payload)
    content = message.get("content")
    if isinstance(content, dict):
        text = content.get("text")
        return _normalize_message_text(text, mention_tokens=mention_tokens) if isinstance(text, str) and text.strip() else None
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            parsed = content
        if isinstance(parsed, dict):
            text = parsed.get("text")
            return _normalize_message_text(text, mention_tokens=mention_tokens) if isinstance(text, str) and text.strip() else None
        if isinstance(parsed, str) and parsed.strip():
            return _normalize_message_text(parsed, mention_tokens=mention_tokens)
    return None


def extract_message_id(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    message_id = message.get("message_id")
    return message_id.strip() if isinstance(message_id, str) and message_id.strip() else None


def extract_message_create_time_ms(payload: dict[str, Any]) -> int | None:
    message = extract_message(payload)
    if message is None:
        return None
    raw_create_time = message.get("create_time")
    if raw_create_time is None:
        return None
    if isinstance(raw_create_time, bool):
        return None
    if isinstance(raw_create_time, int):
        parsed = raw_create_time
    elif isinstance(raw_create_time, str) and raw_create_time.strip():
        try:
            parsed = int(raw_create_time.strip())
        except ValueError:
            return None
    else:
        return None
    if parsed <= 0:
        return None
    if parsed < 10_000_000_000:
        return parsed * 1000
    return parsed


def is_message_stale(
    payload: dict[str, Any],
    *,
    max_age_seconds: int,
    now_ms: int | None = None,
) -> bool:
    if max_age_seconds <= 0:
        return False
    create_time_ms = extract_message_create_time_ms(payload)
    if create_time_ms is None:
        return False
    resolved_now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    return resolved_now_ms - create_time_ms > max_age_seconds * 1000


def extract_message_fingerprint(payload: dict[str, Any], text: str) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    chat_id = extract_chat_id(payload) or ""
    sender_id = _extract_sender_identity(payload)
    parent_id = extract_parent_id(payload) or extract_root_id(payload) or ""
    create_time = str(message.get("create_time") or "").strip()
    normalized_text = _normalize_message_text(text) or ""
    if not (chat_id and sender_id and create_time and normalized_text):
        return None
    return "|".join(
        [
            "lark-message-fingerprint",
            chat_id,
            sender_id,
            parent_id,
            create_time,
            normalized_text,
        ]
    )


def extract_chat_id(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    chat_id = message.get("chat_id")
    return chat_id.strip() if isinstance(chat_id, str) and chat_id.strip() else None


def extract_thread_id(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    thread_id = message.get("thread_id")
    return thread_id.strip() if isinstance(thread_id, str) and thread_id.strip() else None


def extract_parent_id(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    parent_id = message.get("parent_id")
    return parent_id.strip() if isinstance(parent_id, str) and parent_id.strip() else None


def extract_root_id(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    root_id = message.get("root_id")
    return root_id.strip() if isinstance(root_id, str) and root_id.strip() else None


def extract_sender_type(payload: dict[str, Any]) -> str | None:
    event = payload.get("event")
    if not isinstance(event, dict):
        return None
    sender = event.get("sender")
    if not isinstance(sender, dict):
        return None
    sender_type = sender.get("sender_type")
    return sender_type.strip() if isinstance(sender_type, str) and sender_type.strip() else None


def _extract_sender_identity(payload: dict[str, Any]) -> str:
    event = payload.get("event")
    if not isinstance(event, dict):
        return ""
    sender = event.get("sender")
    if not isinstance(sender, dict):
        return ""
    sender_id = sender.get("sender_id")
    if not isinstance(sender_id, dict):
        return ""
    for field in ("open_id", "user_id", "union_id"):
        value = sender_id.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def extract_message_type(payload: dict[str, Any]) -> str | None:
    message = extract_message(payload)
    if message is None:
        return None
    message_type = message.get("message_type")
    return message_type.strip() if isinstance(message_type, str) and message_type.strip() else None


def extract_conversation_thread_id(payload: dict[str, Any]) -> str | None:
    reply_to_id = extract_parent_id(payload) or extract_root_id(payload)
    if reply_to_id:
        return reply_to_id

    thread_id = extract_thread_id(payload)
    if thread_id:
        return thread_id

    message = extract_message(payload)
    if message is None:
        return None

    chat_type = str(message.get("chat_type") or "").strip().lower()
    if chat_type in {"p2p", "private"}:
        chat_id = extract_chat_id(payload)
        if chat_id:
            return chat_id
    elif chat_type in {"group", "chat", "topic_group"}:
        message_id = extract_message_id(payload)
        if message_id:
            return message_id

    return None


def is_message_event(payload: dict[str, Any]) -> bool:
    return extract_event_type(payload) == "im.message.receive_v1"


def is_url_verification(payload: dict[str, Any]) -> bool:
    return payload.get("type") == "url_verification" and isinstance(payload.get("challenge"), str)


def is_message_eligible(
    payload: dict[str, Any],
    *,
    bot_open_id: str,
    bot_user_id: str,
) -> bool:
    message = extract_message(payload)
    if message is None:
        return False

    chat_type = message.get("chat_type")
    if chat_type in ("p2p", "private"):
        return True
    if chat_type not in {"group", "chat", "topic_group"}:
        return False

    mentions = message.get("mentions")
    if not isinstance(mentions, list):
        event = payload.get("event")
        mentions = event.get("mentions") if isinstance(event, dict) else None
    if not isinstance(mentions, list):
        return False

    for mention in mentions:
        if not isinstance(mention, dict):
            continue
        mention_id = mention.get("id")
        if not isinstance(mention_id, dict):
            continue
        open_id = mention_id.get("open_id")
        user_id = mention_id.get("user_id")
        if bot_open_id and open_id == bot_open_id:
            return True
        if bot_user_id and user_id == bot_user_id:
            return True
    return False


@dataclass(slots=True)
class InMemoryDedupStore:
    _entries: dict[str, float]
    _lock: threading.Lock

    def claim(self, key: str, *, ttl_seconds: int) -> bool:
        now = time.monotonic()
        expires_at = now + max(ttl_seconds, 0)
        with self._lock:
            expired = [entry_key for entry_key, entry_expiry in self._entries.items() if entry_expiry <= now]
            for entry_key in expired:
                self._entries.pop(entry_key, None)
            current_expiry = self._entries.get(key)
            if current_expiry is not None and current_expiry > now:
                return True
            self._entries[key] = expires_at
            return False

    def release(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)


@dataclass(slots=True)
class RedisDedupStore:
    redis_client: Any | None = None
    redis_client_factory: Callable[[], Any] = get_redis_client
    key_prefix: str = "policy_runtime:lark:message_dedup:"

    def _client(self) -> Any:
        if self.redis_client is None:
            self.redis_client = self.redis_client_factory()
        return self.redis_client

    def _key(self, key: str) -> str:
        return f"{self.key_prefix}{key}"

    def claim(self, key: str, *, ttl_seconds: int) -> bool:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        try:
            created = self._client().set(self._key(key), "1", nx=True, ex=ttl_seconds)
        except Exception as exc:
            logger.warning(
                "lark.ingress.redis_dedup_failed_open key=%s error=%s",
                key,
                exc,
            )
            return False
        return not bool(created)

    def release(self, key: str) -> None:
        try:
            self._client().delete(self._key(key))
        except Exception as exc:
            logger.warning(
                "lark.ingress.redis_dedup_release_failed key=%s error=%s",
                key,
                exc,
            )


@dataclass(slots=True)
class HybridDedupStore:
    redis_store: RedisDedupStore
    memory_store: InMemoryDedupStore
    _entries: dict[str, float]

    def claim(self, key: str, *, ttl_seconds: int) -> bool:
        if self.redis_store.claim(key, ttl_seconds=ttl_seconds):
            return True
        return self.memory_store.claim(key, ttl_seconds=ttl_seconds)

    def release(self, key: str) -> None:
        self.redis_store.release(key)
        self.memory_store.release(key)


_memory_dedup_store = InMemoryDedupStore(_entries={}, _lock=threading.Lock())
message_dedup_store = HybridDedupStore(
    redis_store=RedisDedupStore(),
    memory_store=_memory_dedup_store,
    _entries=_memory_dedup_store._entries,
)
