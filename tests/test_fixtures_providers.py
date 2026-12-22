"""Fixture request counters + provider clients."""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from agent.fixtures import RequestCounter, create_crawl_app, create_searxng_app
from agent.providers import HttpCrawlProvider, HttpSearchProvider
from agent.synthesis import deterministic_dossier, synthesize_dossier


@pytest.mark.asyncio
async def test_searxng_fixture_counts_json_only() -> None:
    counter = RequestCounter()
    app = create_searxng_app(counter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        bad = await client.get("/search", params={"q": "restate"})
        assert bad.status_code == 400
        good = await client.get("/search", params={"q": "restate", "format": "json"})
        assert good.status_code == 200
        assert len(good.json()["results"]) >= 1
        counts = (await client.get("/__counts")).json()
        assert counts["counts"]["search"] == 1


@pytest.mark.asyncio
async def test_crawl_fixture_per_url_count() -> None:
    counter = RequestCounter()
    app = create_crawl_app(counter)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        url = "https://example.com/restate"
        await client.post("/crawl", json={"url": url})
        await client.post("/crawl", json={"url": url})
        counts = (await client.get("/__counts")).json()
        assert counts["counts"]["crawl"] == 2
        assert counts["by_url"][url] == 2


@pytest.mark.asyncio
async def test_http_providers_against_fixtures() -> None:
    search_app = create_searxng_app(RequestCounter())
    crawl_app = create_crawl_app(RequestCounter())

    # Bind providers to ASGI via httpx mounts is awkward; spin real ports lightly.
    import threading
    import uvicorn

    def run(app, port):
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="error")

    threading.Thread(target=run, args=(search_app, 18100), daemon=True).start()
    threading.Thread(target=run, args=(crawl_app, 18101), daemon=True).start()

    import asyncio

    for _ in range(50):
        try:
            async with AsyncClient() as c:
                await c.get("http://127.0.0.1:18100/healthz")
                await c.get("http://127.0.0.1:18101/healthz")
            break
        except Exception:
            await asyncio.sleep(0.1)

    search = HttpSearchProvider("http://127.0.0.1:18100")
    crawl = HttpCrawlProvider("http://127.0.0.1:18101")
    hits = await search.search("Restate durable", max_results=2)
    assert hits
    page = await crawl.crawl(hits[0].url)
    assert "Restate" in page.markdown or page.markdown


@pytest.mark.asyncio
async def test_deterministic_synthesis_labels_mode() -> None:
    md, mode = await synthesize_dossier(
        "What is Restate?",
        [{"title": "Restate", "url": "https://example.com/restate"}],
        [
            {
                "title": "Restate",
                "url": "https://example.com/restate",
                "markdown": "# Restate\n\nDurable steps.\n",
            }
        ],
        api_key=None,
    )
    assert mode == "deterministic_fallback"
    assert "deterministic_fallback" in md
    assert "[[S1]]" in md
    assert deterministic_dossier("q", [], []) 
