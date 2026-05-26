from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO

import httpx
from pypdf import PdfReader

from policy_insight.models.source import Source
from policy_insight.services.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_insight.services.crawlers.metadata import build_pdf_crawl_metadata
from policy_insight.services.hash_service import normalize_url_for_hash


def _source_crawl_state(source: Source) -> dict:
    if isinstance(source.crawl_state, dict):
        return source.crawl_state
    return {}


def _url_condition_map(value: object) -> dict[str, dict[str, object]]:
    if not isinstance(value, dict):
        return {}

    conditions: dict[str, dict[str, object]] = {}
    for url, state in value.items():
        if not isinstance(url, str) or not url.strip() or not isinstance(state, dict):
            continue
        conditions[normalize_url_for_hash(url)] = dict(state)
    return conditions


class PDFCrawler(BaseCrawler):
    def crawl(self, source: Source) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        urls = crawl_config.get("pdf_urls") or [
            crawl_config.get("entrypoint_url") or source.base_url
        ]
        pdf_state = _source_crawl_state(source).get("pdf", {})
        previous_url_conditions = (
            _url_condition_map(pdf_state.get("url_conditions"))
            if isinstance(pdf_state, dict)
            else {}
        )
        items: list[CrawlItem] = []
        next_url_conditions: dict[str, dict[str, object]] = {}
        not_modified_urls: list[str] = []
        with self._client() as client:
            for url in urls:
                cache_key = normalize_url_for_hash(url)
                previous_state = previous_url_conditions.get(cache_key)
                response = self._get_with_retries(
                    client,
                    url,
                    context="pdf:download",
                    headers=self._conditional_request_headers(previous_state),
                    allow_status_codes={httpx.codes.NOT_MODIFIED},
                )
                next_url_conditions[cache_key] = self._conditional_response_state(
                    response,
                    previous_state=previous_state,
                )
                if response.status_code == httpx.codes.NOT_MODIFIED:
                    not_modified_urls.append(url)
                    continue
                reader = PdfReader(BytesIO(response.content))
                text = "\n".join(page.extract_text() or "" for page in reader.pages)
                items.append(
                    CrawlItem(
                        url=url,
                        raw_html=text,
                        metadata=build_pdf_crawl_metadata(response, reader),
                    )
                )
        pdf_crawl_state: dict[str, object] = {
            "last_checked_at": datetime.now(UTC).isoformat(),
            "last_urls": urls[:10],
            "url_conditions": next_url_conditions,
        }
        if not_modified_urls:
            pdf_crawl_state["not_modified_urls"] = not_modified_urls[:10]
        return CrawlBatch(items=items, crawl_state={"pdf": pdf_crawl_state})
