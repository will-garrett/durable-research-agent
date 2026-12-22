# Crash-Proof Deep Research Agent — Design

## Goal

Accept a research question, discover URLs (SearXNG), crawl to Markdown (Crawl4AI), pause for HITL source approval (Restate awakeable/workflow promise), synthesize a cited Markdown dossier. Every search/crawl/LLM step is journaled by Restate so a mid-crawl worker kill resumes with **zero duplicate fetches**.

## Architecture

```
Browser (AG-UI SSE) ──► FastAPI Gateway ──► Restate Ingress
                              ▲                    │
                              │              ResearchWorkflow
                         Event Outbox         (ctx.run steps)
                         (SQLite, keyed)           │
                              ▲              Fixture / Live
                         Worker emits         SearXNG + Crawl
                         inside ctx.run
```

### Durable workflow steps

1. `search` — one `ctx.run` → SearXNG JSON results  
2. `crawl:{i}:{url}` — one `ctx.run` per URL (partial progress survives crashes)  
3. HITL gate — `ctx.promise("approve_sources")` until Approve Sources  
4. `synthesize` — one `ctx.run` → cited Markdown (live LLM or deterministic fallback)

### AG-UI event decoupling (William #1)

- Append-only SQLite outbox with `UNIQUE(run_id, event_key)`.
- Emissions happen **inside** `ctx.run` so Restate journal replay never re-executes emitters.
- Deterministic keys: `{run_id}:run_started`, `{run_id}:step:search:started`, etc.
- SSE subscribers receive a `STATE_SNAPSHOT` on connect (HITL rehydrate after refresh).

### External idempotency proof (William #2)

- Fixture SearXNG/Crawl servers expose `/__counts` with per-path HTTP counters.
- `demo_crash.sh` and CI assert search count == 1 and crawled URLs stay at 1 after kill/restart.

### Modes (William #3)

- **fixture** (default for CI/demo): request-counting stubs, no Chromium, deterministic synthesis.
- **live**: docker-compose Restate + SearXNG + optional Crawl4AI/LLM.

### Synthesis honesty (William #4)

- State and dossier header label `synthesis_mode: live_llm | deterministic_fallback`.

## Verified upstream versions

| Component | Version / API |
|-----------|----------------|
| Restate server | 1.8.2 |
| restate-sdk | 1.6.0 (`ctx.run_typed`, workflow promises) |
| ag-ui-protocol | 0.1.22 |
| crawl4ai | 0.9.6 (live optional) |
| SearXNG | JSON `format=json` via settings.yml |

## Non-goals

Multi-agent debate, vector stores, auth, production multi-tenant isolation.
