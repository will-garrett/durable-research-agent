"""FastAPI gateway: start runs, SSE AG-UI stream, HITL approve, static UI."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent.config import get_settings
from agent.events import snapshot_for_client
from agent.outbox import EventOutbox


WEB_DIR = Path(__file__).resolve().parents[1] / "web"

app = FastAPI(title="Durable Research Agent Gateway")
if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


class StartResearchRequest(BaseModel):
    question: str = Field(min_length=1)
    max_sources: int = 3
    run_id: str | None = None


class ApproveRequest(BaseModel):
    approved: bool = True
    note: str | None = None


def _outbox() -> EventOutbox:
    return EventOutbox(get_settings().outbox_path)


async def _start_workflow(run_id: str, question: str, max_sources: int) -> dict[str, Any]:
    settings = get_settings()
    payload = {"run_id": run_id, "question": question, "max_sources": max_sources}
    # Always use /send so HITL pause never blocks the gateway HTTP request.
    send_url = f"{settings.restate_ingress}/ResearchWorkflow/{run_id}/run/send"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            send_url,
            json=payload,
            headers={"content-type": "application/json"},
        )
        if resp.status_code not in (200, 202, 201):
            raise HTTPException(
                status_code=502,
                detail=f"Restate start failed: {resp.status_code} {resp.text}",
            )
        try:
            body = resp.json()
        except Exception:
            body = {"status": "accepted"}
        return body


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_path = WEB_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse("<h1>Durable Research Agent</h1><p>web/ missing</p>")
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/healthz")
async def healthz() -> dict[str, Any]:
    settings = get_settings()
    return {
        "status": "ok",
        "mode": settings.mode,
        "synthesis_mode": settings.synthesis_mode,
        "restate_ingress": settings.restate_ingress,
    }


@app.post("/api/research")
async def start_research(body: StartResearchRequest) -> dict[str, Any]:
    run_id = body.run_id or f"run-{uuid.uuid4().hex[:10]}"
    settings = get_settings()
    outbox = _outbox()
    outbox.put_state(
        run_id,
        {
            "run_id": run_id,
            "question": body.question,
            "phase": "starting",
            "revision": 0,
            "awaiting_approval": False,
            "steps": [],
            "synthesis_mode": settings.synthesis_mode,
            "mode": settings.mode,
        },
    )
    await _start_workflow(run_id, body.question, body.max_sources)
    return {
        "run_id": run_id,
        "question": body.question,
        "synthesis_mode": settings.synthesis_mode,
        "mode": settings.mode,
    }


@app.post("/api/runs/{run_id}/approve")
async def approve_sources(run_id: str, body: ApproveRequest | None = None) -> dict[str, Any]:
    settings = get_settings()
    payload = (body.model_dump() if body else {"approved": True})
    url = f"{settings.restate_ingress}/ResearchWorkflow/{run_id}/approve"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=payload, headers={"content-type": "application/json"})
    if resp.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"approve failed: {resp.status_code} {resp.text}")
    return {"run_id": run_id, "status": "approved"}


@app.get("/api/runs/{run_id}/state")
async def get_state(run_id: str) -> dict[str, Any]:
    return snapshot_for_client(_outbox(), run_id)


@app.get("/api/runs/{run_id}/events")
async def sse_events(run_id: str, after_id: int = 0) -> StreamingResponse:
    outbox = _outbox()

    async def gen() -> AsyncIterator[str]:
        # Rehydrate: always send a STATE_SNAPSHOT first so a refreshed browser recovers HITL.
        snap = snapshot_for_client(outbox, run_id)
        rehydrate = {
            "type": "STATE_SNAPSHOT",
            "snapshot": snap["state"],
            "metadata": {"rehydrate": True},
        }
        yield f"data: {json.dumps(rehydrate)}\n\n"

        cursor = after_id
        idle_rounds = 0
        while True:
            batch = outbox.list_events(run_id, after_id=cursor)
            if batch:
                idle_rounds = 0
                for event in batch:
                    cursor = int(event["_outbox_id"])
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("type") == "RUN_FINISHED":
                        yield "data: {\"type\":\"CUSTOM\",\"name\":\"sse_done\",\"value\":true}\n\n"
                        return
            else:
                idle_rounds += 1
                state = outbox.get_state(run_id) or {}
                if state.get("phase") == "finished" and idle_rounds > 5:
                    return
                yield ": keepalive\n\n"
                await asyncio.sleep(0.25)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/fixtures/counts")
async def fixture_counts() -> dict[str, Any]:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10.0) as client:
        search = await client.get(f"{settings.searxng_url}/__counts")
        crawl = await client.get(f"{settings.crawl_url}/__counts")
    return {"search": search.json(), "crawl": crawl.json()}


@app.post("/api/fixtures/reset")
async def fixture_reset() -> dict[str, str]:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=10.0) as client:
        await client.post(f"{settings.searxng_url}/__reset")
        await client.post(f"{settings.crawl_url}/__reset")
    return {"status": "ok"}


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "agent.app:app",
        host=settings.gateway_host,
        port=settings.gateway_port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
