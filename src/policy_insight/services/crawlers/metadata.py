from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

_PDF_DATE_RE = re.compile(
    r"^D:(?P<year>\d{4})(?P<month>\d{2})(?P<day>\d{2})"
    r"(?P<hour>\d{2})(?P<minute>\d{2})(?P<second>\d{2})"
    r"(?:(?P<tz>Z|[+\-])(?P<tz_hour>\d{2})'?(?P<tz_minute>\d{2})'?)?$"
)


def parse_http_datetime(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return parsedate_to_datetime(value.strip()).astimezone(UTC)
    except (TypeError, ValueError, IndexError):
        return None


def parse_pdf_datetime(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    match = _PDF_DATE_RE.match(value.strip())
    if match is None:
        return None

    tz_token = match.group("tz")
    if tz_token in {None, "Z"}:
        tzinfo = UTC
    else:
        offset = timedelta(
            hours=int(match.group("tz_hour") or "0"),
            minutes=int(match.group("tz_minute") or "0"),
        )
        if tz_token == "-":
            offset = -offset
        tzinfo = timezone(offset)

    try:
        parsed = datetime(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            int(match.group("hour")),
            int(match.group("minute")),
            int(match.group("second")),
            tzinfo=tzinfo,
        )
    except ValueError:
        return None
    return parsed.astimezone(UTC)


def build_http_crawl_metadata(response: httpx.Response) -> dict[str, Any]:
    headers = getattr(response, "headers", {})
    last_modified = headers.get("last-modified")
    if not isinstance(last_modified, str) or not last_modified.strip():
        return {}
    return {"http_last_modified": last_modified.strip()}


def build_pdf_crawl_metadata(response: httpx.Response, reader: Any) -> dict[str, Any]:
    metadata: dict[str, Any] = {"content_type": "pdf"}
    metadata.update(build_http_crawl_metadata(response))

    pdf_metadata = getattr(reader, "metadata", None)
    if pdf_metadata is None:
        return metadata

    creation_date = parse_pdf_datetime(pdf_metadata.get("/CreationDate"))
    if creation_date is not None:
        metadata["pdf_creation_date"] = creation_date.isoformat()

    modification_date = parse_pdf_datetime(pdf_metadata.get("/ModDate"))
    if modification_date is not None:
        metadata["pdf_modification_date"] = modification_date.isoformat()

    return metadata
