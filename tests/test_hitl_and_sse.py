"""HITL state rehydrate + SSE framing helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from agent.app import app
from agent.config import get_settings
from agent.events import AguiEmitter
from agent.outbox import EventOutbox


@pytest.fixture(autouse=True)
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DRA_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_state_endpoint_rehydrates_hitl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRA_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    settings = get_settings()
    box = EventOutbox(settings.outbox_path)
    em = AguiEmitter(box, "run-rehydrate")
    em.state_snapshot(
        {
            "run_id": "run-rehydrate",
            "phase": "awaiting_approval",
            "awaiting_approval": True,
            "revision": 2,
            "sources": [{"title": "X", "url": "https://example.com/x"}],
            "outline": ["1. X"],
            "synthesis_mode": "deterministic_fallback",
        }
    )
    em.hitl_interrupt([{"title": "X", "url": "https://example.com/x"}], ["1. X"])

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/runs/run-rehydrate/state")
        assert resp.status_code == 200
        body = resp.json()
        assert body["state"]["awaiting_approval"] is True
        assert body["state"]["sources"][0]["title"] == "X"
        assert any(e.get("name") == "hitl_approve_sources" for e in body["events"])


@pytest.mark.asyncio
async def test_sse_starts_with_state_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRA_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    settings = get_settings()
    box = EventOutbox(settings.outbox_path)
    em = AguiEmitter(box, "run-sse")
    em.run_started()
    em.state_snapshot(
        {
            "run_id": "run-sse",
            "phase": "started",
            "revision": 1,
            "awaiting_approval": False,
            "steps": [],
        }
    )
    em.run_finished(result={"ok": True})

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream("GET", "/api/runs/run-sse/events") as resp:
            assert resp.status_code == 200
            chunks: list[str] = []
            async for line in resp.aiter_lines():
                if line.startswith("data: "):
                    chunks.append(line[6:])
                if len(chunks) >= 3:
                    break
    first = json.loads(chunks[0])
    assert first["type"] == "STATE_SNAPSHOT"
    assert first.get("metadata", {}).get("rehydrate") is True
