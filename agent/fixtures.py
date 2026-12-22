"""Deterministic SearXNG + Crawl stubs with authoritative request counters."""

from __future__ import annotations

import hashlib
import json
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import uvicorn


class RequestCounter:
    """Thread-safe HTTP request counter used as the external idempotency oracle."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self._by_url: dict[str, int] = {}

    def hit(self, key: str, *, url: str | None = None) -> int:
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + 1
            if url is not None:
                self._by_url[url] = self._by_url.get(url, 0) + 1
            return self._counts[key]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counts": dict(self._counts),
                "by_url": dict(self._by_url),
            }

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self._by_url.clear()


FIXTURE_DOCS: dict[str, dict[str, str]] = {
    "https://example.com/restate": {
        "title": "Restate durable execution",
        "markdown": (
            "# Restate\n\nRestate journals every `ctx.run` step so crashes resume "
            "without re-executing completed side effects.\n"
        ),
    },
    "https://example.com/searxng": {
        "title": "SearXNG metasearch",
        "markdown": (
            "# SearXNG\n\nSelf-hosted metasearch engine. Enable JSON with "
            "`formats: [html, json]` in settings.yml.\n"
        ),
    },
    "https://example.com/crawl4ai": {
        "title": "Crawl4AI markdown extraction",
        "markdown": (
            "# Crawl4AI\n\nTurns URLs into clean Markdown suitable for LLM synthesis.\n"
        ),
    },
    "https://example.com/ag-ui": {
        "title": "AG-UI protocol",
        "markdown": (
            "# AG-UI\n\nStreaming SSE events: RUN_STARTED, STEP_*, STATE_SNAPSHOT, "
            "TEXT_MESSAGE_*, CUSTOM.\n"
        ),
    },
}


def _default_results(query: str) -> list[dict[str, str]]:
    # Deterministic ordering from fixtures, biased by query tokens.
    tokens = {t.lower() for t in query.split() if t}
    ranked = []
    for url, doc in FIXTURE_DOCS.items():
        score = sum(1 for t in tokens if t in doc["title"].lower() or t in doc["markdown"].lower())
        ranked.append((score, url, doc))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    results = []
    for score, url, doc in ranked:
        results.append(
            {
                "title": doc["title"],
                "url": url,
                "content": doc["markdown"].split("\n", 1)[0].lstrip("# ").strip(),
                "engine": "fixture",
                "score": score,
            }
        )
    return results


def create_searxng_app(counter: RequestCounter | None = None) -> FastAPI:
    counter = counter or RequestCounter()
    app = FastAPI(title="Fixture SearXNG")
    app.state.counter = counter

    @app.get("/search")
    async def search(request: Request) -> JSONResponse:
        params = dict(request.query_params)
        fmt = params.get("format", "html")
        if fmt != "json":
            return JSONResponse({"error": "enable format=json"}, status_code=400)
        q = params.get("q") or ""
        counter.hit("search", url=f"search:{q}")
        return JSONResponse({"query": q, "results": _default_results(q)})

    @app.get("/__counts")
    async def counts() -> dict[str, Any]:
        return counter.snapshot()

    @app.post("/__reset")
    async def reset() -> dict[str, str]:
        counter.reset()
        return {"status": "ok"}

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def create_crawl_app(counter: RequestCounter | None = None) -> FastAPI:
    counter = counter or RequestCounter()
    app = FastAPI(title="Fixture Crawl4AI")
    app.state.counter = counter

    @app.post("/crawl")
    async def crawl(payload: dict[str, Any]) -> JSONResponse:
        url = payload.get("url") or ""
        counter.hit("crawl", url=url)
        doc = FIXTURE_DOCS.get(url)
        if doc is None:
            digest = hashlib.sha1(url.encode()).hexdigest()[:8]
            doc = {
                "title": f"Page {digest}",
                "markdown": f"# {url}\n\nFixture body for `{url}`.\n",
            }
        return JSONResponse({"url": url, "title": doc["title"], "markdown": doc["markdown"]})

    @app.get("/__counts")
    async def counts() -> dict[str, Any]:
        return counter.snapshot()

    @app.post("/__reset")
    async def reset() -> dict[str, str]:
        counter.reset()
        return {"status": "ok"}

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def main() -> None:
    """Run both fixture services (search :8100, crawl :8101) in-process via two threads."""
    import os

    search_port = int(os.environ.get("DRA_SEARCH_PORT", "8100"))
    crawl_port = int(os.environ.get("DRA_CRAWL_PORT", "8101"))
    search_counter = RequestCounter()
    crawl_counter = RequestCounter()

    def run_search() -> None:
        uvicorn.run(
            create_searxng_app(search_counter),
            host="127.0.0.1",
            port=search_port,
            log_level="warning",
        )

    def run_crawl() -> None:
        uvicorn.run(
            create_crawl_app(crawl_counter),
            host="127.0.0.1",
            port=crawl_port,
            log_level="warning",
        )

    t1 = threading.Thread(target=run_search, daemon=True)
    t2 = threading.Thread(target=run_crawl, daemon=True)
    t1.start()
    t2.start()
    print(json.dumps({"search": search_port, "crawl": crawl_port}))
    t1.join()
    t2.join()


if __name__ == "__main__":
    main()
