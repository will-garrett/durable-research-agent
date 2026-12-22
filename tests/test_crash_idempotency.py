"""Crash-replay idempotency: journaled side effects + outbox keys never double-fire."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

import pytest
from httpx import ASGITransport, AsyncClient

from agent.events import AguiEmitter
from agent.fixtures import RequestCounter, create_crawl_app, create_searxng_app
from agent.outbox import EventOutbox
from agent.providers import HttpCrawlProvider, HttpSearchProvider


class FakeJournal:
    """Minimal stand-in for Restate ctx.run_typed replay semantics."""

    def __init__(self) -> None:
        self.entries: dict[str, Any] = {}
        self.executions: dict[str, int] = {}

    async def run_typed(self, name: str, fn: Callable, *args, **kwargs):
        if name in self.entries:
            return self.entries[name]
        self.executions[name] = self.executions.get(name, 0) + 1
        result = fn(*args, **kwargs)
        if hasattr(result, "__await__"):
            result = await result
        self.entries[name] = result
        return result


@pytest.mark.asyncio
async def test_journal_replay_skips_search_and_crawl(tmp_path: Path) -> None:
    search_counter = RequestCounter()
    crawl_counter = RequestCounter()
    search_app = create_searxng_app(search_counter)
    crawl_app = create_crawl_app(crawl_counter)

    # Serve fixtures on ephemeral ASGI via httpx is enough if we call apps directly,
    # but providers need HTTP — use ASGITransport wrappers through a tiny local loopback.
    import threading
    import uvicorn
    import asyncio

    threading.Thread(
        target=lambda: uvicorn.run(search_app, host="127.0.0.1", port=18200, log_level="error"),
        daemon=True,
    ).start()
    threading.Thread(
        target=lambda: uvicorn.run(crawl_app, host="127.0.0.1", port=18201, log_level="error"),
        daemon=True,
    ).start()
    for _ in range(50):
        try:
            async with AsyncClient() as c:
                await c.get("http://127.0.0.1:18200/healthz")
                await c.get("http://127.0.0.1:18201/healthz")
            break
        except Exception:
            await asyncio.sleep(0.05)

    outbox = EventOutbox(tmp_path / "outbox.sqlite3")
    emitter = AguiEmitter(outbox, run_id="run-crash")
    journal = FakeJournal()
    search = HttpSearchProvider("http://127.0.0.1:18200")
    crawl = HttpCrawlProvider("http://127.0.0.1:18201")

    async def pipeline() -> list[str]:
        emitter.run_started()

        async def do_search():
            emitter.step_started("search", cache="fresh")
            hits = await search.search("Restate", max_results=2)
            emitter.step_finished("search", cache="fresh")
            return [h.url for h in hits]

        urls = await journal.run_typed("search", do_search)
        pages = []
        for i, url in enumerate(urls):
            step = f"crawl_{i}"

            async def do_crawl(u=url, sn=step):
                emitter.step_started(sn, cache="fresh")
                page = await crawl.crawl(u)
                emitter.step_finished(sn, cache="fresh")
                return page.markdown

            pages.append(await journal.run_typed(f"crawl:{i}:{url}", do_crawl))
        return pages

    # First execution (crash after crawl_0): only run search + first crawl
    async def partial() -> None:
        emitter.run_started()

        async def do_search():
            emitter.step_started("search", cache="fresh")
            hits = await search.search("Restate", max_results=2)
            emitter.step_finished("search", cache="fresh")
            return [h.url for h in hits]

        urls = await journal.run_typed("search", do_search)
        url0 = urls[0]

        async def do_crawl0(u=url0):
            emitter.step_started("crawl_0", cache="fresh")
            page = await crawl.crawl(u)
            emitter.step_finished("crawl_0", cache="fresh")
            return page.markdown

        await journal.run_typed(f"crawl:0:{url0}", do_crawl0)

    await partial()
    assert search_counter.snapshot()["counts"]["search"] == 1
    assert crawl_counter.snapshot()["counts"]["crawl"] == 1

    # Resume / full pipeline replay — completed steps must not re-hit HTTP
    await pipeline()
    assert search_counter.snapshot()["counts"]["search"] == 1
    assert crawl_counter.snapshot()["counts"]["crawl"] == 2
    assert journal.executions["search"] == 1
    assert all(n == 1 for n in crawl_counter.snapshot()["by_url"].values())

    # Outbox must not duplicate RUN_STARTED / STEP_STARTED for search
    keys = [e["_event_key"] for e in outbox.list_events("run-crash")]
    assert keys.count("run-crash:run_started") == 1
    assert keys.count("run-crash:step:search:started") == 1
