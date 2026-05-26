from __future__ import annotations

from policy_runtime.domains.crawling.contracts import RuntimeSourceRecord
from policy_runtime.infrastructure.crawlers.api import APICrawler
from policy_runtime.infrastructure.crawlers.base import BaseCrawler, CrawlBatch, CrawlItem
from policy_runtime.infrastructure.crawlers.pdf import PDFCrawler
from policy_runtime.infrastructure.crawlers.rss import RSSCrawler
from policy_runtime.infrastructure.crawlers.web import WebCrawler

_CRAWLER_TYPES: dict[str, type[BaseCrawler]] = {
    "api": APICrawler,
    "crawler": WebCrawler,
    "pdf": PDFCrawler,
    "rss": RSSCrawler,
    "web": WebCrawler,
}


def resolve_runtime_crawler(source: RuntimeSourceRecord) -> BaseCrawler:
    crawl_method = source.crawl_method.strip().lower()
    crawler_type = _CRAWLER_TYPES.get(crawl_method)
    if crawler_type is None:
        raise ValueError(f"unsupported runtime crawl method: {source.crawl_method}")
    return crawler_type()


__all__ = [
    "APICrawler",
    "BaseCrawler",
    "CrawlBatch",
    "CrawlItem",
    "PDFCrawler",
    "RSSCrawler",
    "WebCrawler",
    "resolve_runtime_crawler",
]
