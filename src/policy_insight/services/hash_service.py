from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_WHITESPACE_RE = re.compile(r"\s+")
_PATH_SLASH_RE = re.compile(r"/+")
_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "mkt_tok",
    "_hsenc",
    "_hsmi",
    "igshid",
    "ref",
    "ref_src",
    "source",
}


def normalize_text_for_hash(value: str) -> str:
    value = value.strip().lower()
    return _WHITESPACE_RE.sub(" ", value)


def _is_tracking_query_param(key: str) -> bool:
    normalized = key.strip().lower()
    return normalized.startswith("utm_") or normalized in _TRACKING_QUERY_KEYS


def normalize_url_for_hash(value: str) -> str:
    candidate = value.strip()
    if not candidate:
        return ""

    parsed = urlparse(candidate)
    scheme = parsed.scheme.lower() or "https"
    hostname = (parsed.hostname or "").lower()
    if not hostname and parsed.netloc:
        hostname = parsed.netloc.lower()

    port = parsed.port
    netloc = hostname
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"

    path = _PATH_SLASH_RE.sub("/", parsed.path or "/")
    if path != "/":
        path = path.rstrip("/") or "/"

    query_items = [
        (key, val)
        for key, val in parse_qsl(parsed.query, keep_blank_values=True)
        if not _is_tracking_query_param(key)
    ]
    query_items.sort(key=lambda item: (item[0], item[1]))
    query = urlencode(query_items, doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def compute_body_hash(body: str) -> str:
    normalized_body = normalize_text_for_hash(body)
    return hashlib.sha256(normalized_body.encode("utf-8")).hexdigest()


def compute_content_hash(*, url: str, body: str) -> str:
    normalized = f"{normalize_url_for_hash(url)}\n{compute_body_hash(body)}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
