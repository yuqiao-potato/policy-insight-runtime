from __future__ import annotations

from io import BytesIO
from typing import Any
from urllib.parse import unquote, urlparse

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_runtime.infrastructure.crawlers.discovery import build_discovery_rules


class PDFCrawler(BaseCrawler):
    def crawl(self, source: RuntimeSourceRecord) -> CrawlBatch:
        crawl_config = source.crawl_config if isinstance(source.crawl_config, dict) else {}
        urls = _candidate_urls(source, crawl_config)
        rules = build_discovery_rules(crawl_config)
        metadata_rules = _rule_metadata(rules)
        items: list[CrawlItem] = []
        timeout = _source_timeout(crawl_config, default=self.timeout)

        with self._client(headers={"Accept": "application/pdf,*/*"}) as client:
            for url in urls:
                response = self._get_with_retries(client, url, timeout=timeout)
                items.append(
                    CrawlItem(
                        url=str(response.url),
                        canonical_url=str(response.url),
                        title=_title_from_url(str(response.url)),
                        raw_html=_extract_pdf_text(response.content),
                        crawl_metadata={
                            "content_type": response.headers.get("content-type", ""),
                            **metadata_rules,
                        },
                    )
                )

        return CrawlBatch(items=items, crawl_state={"urls": urls})


def _candidate_urls(source: RuntimeSourceRecord, crawl_config: dict[str, Any]) -> list[str]:
    configured = crawl_config.get("pdf_urls")
    if isinstance(configured, list):
        urls = [str(item).strip() for item in configured if str(item).strip()]
        if urls:
            return urls
    list_page_urls = crawl_config.get("list_page_urls")
    if isinstance(list_page_urls, list):
        urls = [str(item).strip() for item in list_page_urls if str(item).strip()]
        if urls:
            return urls
    entrypoint = str(crawl_config.get("entrypoint_url") or source.base_url).strip()
    return [entrypoint] if entrypoint else []


def _title_from_url(url: str) -> str:
    path = unquote(urlparse(url).path or "")
    filename = path.rsplit("/", 1)[-1].strip()
    if filename.lower().endswith(".pdf"):
        filename = filename[:-4]
    return " ".join(filename.replace("-", " ").replace("_", " ").split())


def _extract_pdf_text(content: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return content.decode("utf-8", errors="ignore")

    reader = PdfReader(BytesIO(content))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _rule_metadata(rules: object) -> dict[str, object]:
    return {
        "required_terms": list(getattr(rules, "required_terms", []) or []),
        "blocked_terms": list(getattr(rules, "blocked_terms", []) or []),
        "allow_patterns": list(getattr(rules, "allow_patterns", []) or []),
        "deny_patterns": list(getattr(rules, "deny_patterns", []) or []),
    }


def _source_timeout(crawl_config: dict[str, Any], *, default: float) -> float:
    value = crawl_config.get("http_timeout_seconds")
    if isinstance(value, (int, float)) and float(value) > 0:
        return float(value)
    if isinstance(value, str):
        try:
            parsed = float(value)
        except ValueError:
            return default
        if parsed > 0:
            return parsed
    return default
