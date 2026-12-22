"""Pluggable search / crawl / synthesize providers (fixture or live)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from agent.config import Settings, get_settings


@dataclass
class SearchHit:
    title: str
    url: str
    content: str

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "url": self.url, "content": self.content}


@dataclass
class CrawledPage:
    url: str
    title: str
    markdown: str

    def as_dict(self) -> dict[str, Any]:
        return {"url": self.url, "title": self.title, "markdown": self.markdown}


class SearchProvider(Protocol):
    async def search(self, query: str, *, max_results: int = 3) -> list[SearchHit]: ...


class CrawlProvider(Protocol):
    async def crawl(self, url: str) -> CrawledPage: ...


class HttpSearchProvider:
    """SearXNG-compatible JSON search client."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def search(self, query: str, *, max_results: int = 3) -> list[SearchHit]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(
                f"{self.base_url}/search",
                params={"q": query, "format": "json"},
            )
            resp.raise_for_status()
            data = resp.json()
        hits: list[SearchHit] = []
        for item in data.get("results", [])[:max_results]:
            hits.append(
                SearchHit(
                    title=item.get("title") or item.get("url") or "untitled",
                    url=item["url"],
                    content=item.get("content") or item.get("snippet") or "",
                )
            )
        return hits


class HttpCrawlProvider:
    """HTTP crawl facade used by both fixture stub and optional Crawl4AI sidecar."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def crawl(self, url: str) -> CrawledPage:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{self.base_url}/crawl", json={"url": url})
            resp.raise_for_status()
            data = resp.json()
        return CrawledPage(
            url=data.get("url") or url,
            title=data.get("title") or url,
            markdown=data.get("markdown") or "",
        )


class LiveCrawl4AIProvider:
    """Optional live Crawl4AI adapter (requires crawl4ai + browser)."""

    async def crawl(self, url: str) -> CrawledPage:
        from crawl4ai import AsyncWebCrawler  # type: ignore

        async with AsyncWebCrawler() as crawler:
            result = await crawler.arun(url=url)
        md = getattr(result, "markdown", None) or ""
        if hasattr(md, "raw_markdown"):
            md = md.raw_markdown
        title = url
        metadata = getattr(result, "metadata", None) or {}
        if isinstance(metadata, dict) and metadata.get("title"):
            title = metadata["title"]
        return CrawledPage(url=url, title=title, markdown=str(md))


def build_search_provider(settings: Settings | None = None) -> SearchProvider:
    settings = settings or get_settings()
    return HttpSearchProvider(settings.searxng_url)


def build_crawl_provider(settings: Settings | None = None) -> CrawlProvider:
    settings = settings or get_settings()
    if settings.is_fixture:
        return HttpCrawlProvider(settings.crawl_url)
    # Prefer sidecar HTTP crawl endpoint when configured; else in-process Crawl4AI.
    if settings.crawl_url:
        return HttpCrawlProvider(settings.crawl_url)
    return LiveCrawl4AIProvider()
