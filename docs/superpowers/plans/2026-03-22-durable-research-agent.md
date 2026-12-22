# Durable Research Agent Implementation Plan

> Executed in-session for the MVP vertical slice.

**Goal:** Crash-proof research workflow with Restate journaling, HITL, AG-UI SSE, and external request-count proof.

**Tech Stack:** Restate 1.8.2 + restate-sdk 1.6.0, ag-ui-protocol 0.1.22, FastAPI, fixture SearXNG/Crawl, optional Crawl4AI/OpenAI.

## Tasks (completed)

- [x] Pin upstream versions in `pyproject.toml`
- [x] Outbox-keyed AG-UI events (William #1)
- [x] Request-counting fixtures + demo assertions (William #2)
- [x] Fixture mode + docker-compose live path (William #3)
- [x] Label `live_llm` vs `deterministic_fallback` (William #4)
- [x] README architecture + polished `demo_crash.sh` output (William #5)
- [x] pytest + real Restate binary crash demo
