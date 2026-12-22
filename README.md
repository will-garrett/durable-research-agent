# Durable Research Agent

Crash-proof deep research MVP: **SearXNG → Crawl4AI → Restate HITL → cited Markdown dossier**, streamed to a Live HITL UI via the **AG-UI** SSE protocol.

Killing the worker mid-crawl and restarting it resumes from the next journaled step with **zero duplicate SearXNG or Crawl4AI HTTP calls** (proven by external request counters, not just UI badges).

## 60-second demo

```bash
pip install -e ".[dev]"
chmod +x scripts/*.sh
make demo          # or: ./scripts/demo_crash.sh
```

What you will see:

1. Fixture SearXNG + Crawl stubs start (request-counting oracles)
2. **Real Restate 1.8.2** server binary starts
3. Worker + gateway start; a research run begins
4. After `search` + `crawl_0` + `crawl_1`, the **worker PID is killed**
5. Worker restarts; Restate replays completed steps from the journal
6. HITL **Approve Sources** resumes the awakeable/promise
7. Deterministic cited dossier prints (or live LLM if `OPENAI_API_KEY` is set)
8. Script asserts external counters: `search == 1`, each URL crawled exactly once

Open the UI at `http://127.0.0.1:8000` while a stack is running.

## Architecture

```
┌────────────┐  SSE AG-UI   ┌─────────────┐  prefer-async  ┌──────────────┐
│  Web HITL  │◄────────────►│   Gateway   │───────────────►│ Restate      │
│  (web/)    │  approve POST│  FastAPI    │◄── deploy ─────│ server 1.8.2 │
└────────────┘              └──────┬──────┘                └──────┬───────┘
                                   │ outbox SQLite                 │ invoke
                                   ▼                               ▼
                            ┌─────────────┐               ┌────────────────┐
                            │ EventOutbox │◄── emit once ─│ ResearchWorker │
                            │ keyed by    │   inside      │ ctx.run_typed  │
                            │ step ID     │   ctx.run     │ + HITL promise │
                            └─────────────┘               └────────┬───────┘
                                                                   │
                                          ┌────────────────────────┼──────────────┐
                                          ▼                        ▼              ▼
                                   SearXNG JSON              Crawl HTTP     OpenAI (opt)
                                   (live or fixture)         (live/fixture)  else fallback
```

### Durability & HITL

| Step | Restate primitive | Crash behavior |
|------|-------------------|----------------|
| `search` | `ctx.run_typed("search", …)` | Replay returns journaled hits — **no re-fetch** |
| `crawl:{i}:{url}` | one `ctx.run_typed` **per URL** | Partial crawl progress survives |
| Approve Sources | `ctx.promise("approve_sources")` | Worker can die while paused; UI rehydrates |
| `synthesize` | `ctx.run_typed("synthesize", …)` | Dossier generated once |

### AG-UI event decoupling

Events are appended to a SQLite **outbox** with `UNIQUE(run_id, event_key)`. Emission happens **inside** `ctx.run`, so Restate replay never re-executes emitters (no timeline flicker / duplicate badges). SSE clients always get a `STATE_SNAPSHOT` first so a browser refresh during HITL rehydrates cleanly.

### External idempotency proof

Fixture servers expose `/__counts`. `scripts/demo_crash.sh` and CI assert those counters — not the app’s own logs.

## Modes

| Mode | How | Synthesis label |
|------|-----|-----------------|
| **fixture** (default) | Local request-counting SearXNG + Crawl stubs | `deterministic_fallback` unless `OPENAI_API_KEY` |
| **live** | `docker compose up` Restate + SearXNG; point `DRA_SEARXNG_URL` at `:8088` | `live_llm` when `OPENAI_API_KEY` set |

The dossier and UI badges always label synthesis as **`live_llm`** or **`deterministic_fallback`**.

## Verified upstream versions

| Component | Version / API |
|-----------|----------------|
| Restate server | **1.8.2** (GitHub release binary; image `restatedev/restate:1.8.2`) |
| `restate-sdk` | **1.6.0** — `ctx.run_typed`, workflow promises |
| `ag-ui-protocol` | **0.1.22** — `RUN_*`, `STEP_*`, `STATE_SNAPSHOT`, `TEXT_MESSAGE_*`, `CUSTOM` |
| `crawl4ai` | **0.9.6** (optional live extra) |
| SearXNG | JSON via `search.formats: [html, json]` in `searxng/settings.yml` |

## Layout

```
agent/workflow.py   # Restate ResearchWorkflow
agent/events.py     # AG-UI emitters + outbox keys
agent/fixtures.py   # request-counting SearXNG/Crawl stubs
agent/app.py        # Gateway + SSE + HITL approve
web/                # Live HITL UI
scripts/demo_crash.sh
docker-compose.yml  # Restate + SearXNG
```

## Commands

```bash
make install     # pip install -e ".[dev]"
make test        # pytest
make demo        # full crash/resume demo (real Restate + fixtures)
docker compose up -d   # optional live Restate + SearXNG
```

### Environment

| Variable | Default | Purpose |
|----------|---------|---------|
| `DRA_MODE` | `fixture` | `fixture` or `live` |
| `DRA_SEARXNG_URL` | `http://127.0.0.1:8100` | Search backend |
| `DRA_CRAWL_URL` | `http://127.0.0.1:8101` | Crawl backend |
| `DRA_RESTATE_INGRESS` | `http://127.0.0.1:8080` | Restate ingress |
| `OPENAI_API_KEY` | unset | Enables `live_llm` synthesis |

## Tests

```bash
pytest -q
./scripts/demo_crash.sh
```

Unit tests cover outbox dedupe, AG-UI framing, HITL rehydrate, fixture counters, and a FakeJournal crash-replay simulation. The demo script is the integration proof against a **real Restate server binary** (Docker is not required on the agent VM).
