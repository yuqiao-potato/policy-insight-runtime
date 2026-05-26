from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlparse

_URL_DATE_PATTERNS = (
    re.compile(r"/(?P<year>(?:19|20)\d{2})/(?P<month>\d{1,2})/(?P<day>\d{1,2})(?:/|$)"),
    re.compile(r"/(?P<year>(?:19|20)\d{2})/(?P<month>\d{1,2})(?:/|$)"),
    re.compile(r"(?<!\d)(?P<year>(?:19|20)\d{2})-(?P<month>\d{2})-(?P<day>\d{2})(?!\d)"),
)


def infer_published_at_from_url_hint(url: str | None) -> tuple[datetime | None, str | None]:
    if not isinstance(url, str) or not url.strip():
        return None, None
    candidate = url.strip()
    parsed = urlparse(candidate)
    search_space = [parsed.path or "", candidate]
    for value in search_space:
        for pattern in _URL_DATE_PATTERNS:
            match = pattern.search(value)
            if match is None:
                continue
            try:
                precision = "day" if match.groupdict().get("day") else "month"
                return datetime(
                    int(match.group("year")),
                    int(match.group("month")),
                    int(match.groupdict().get("day") or 1),
                    tzinfo=UTC,
                ), precision
            except ValueError:
                continue
    return None, None


def infer_published_at_from_url(url: str | None) -> datetime | None:
    published_at, _precision = infer_published_at_from_url_hint(url)
    return published_at


def resolve_publication_datetime(
    published_at: datetime | None,
    *,
    canonical_url: str | None = None,
    url: str | None = None,
) -> datetime | None:
    return (
        published_at
        or infer_published_at_from_url(canonical_url)
        or infer_published_at_from_url(url)
    )
