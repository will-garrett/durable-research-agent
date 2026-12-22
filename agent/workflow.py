"""Restate ResearchWorkflow: search → crawl N → HITL approve → synthesize."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

import restate
from restate import WorkflowContext, WorkflowSharedContext

from agent.config import get_settings
from agent.events import AguiEmitter
from agent.outbox import EventOutbox
from agent.providers import build_crawl_provider, build_search_provider
from agent.synthesis import synthesize_dossier


research_workflow = restate.Workflow("ResearchWorkflow")

# Process-local counters (worker lifetime only — NEVER journal these via ctx.set).
INVOCATION_COUNTERS: dict[str, int] = {
    "search": 0,
    "crawl": 0,
    "synthesize": 0,
}


def reset_invocation_counters() -> None:
    for key in INVOCATION_COUNTERS:
        INVOCATION_COUNTERS[key] = 0


def _outbox() -> EventOutbox:
    return EventOutbox(get_settings().outbox_path)


def _bump(step: str) -> int:
    INVOCATION_COUNTERS[step] = INVOCATION_COUNTERS.get(step, 0) + 1
    return INVOCATION_COUNTERS[step]


@research_workflow.main()
async def run(ctx: WorkflowContext, request: dict[str, Any]) -> dict[str, Any]:
    """Durable research pipeline. Journaled steps survive worker crashes."""
    settings = get_settings()
    run_id = str(request.get("run_id") or ctx.key())
    question = str(request.get("question") or "").strip()
    max_sources = int(request.get("max_sources") or settings.max_sources)
    if not question:
        raise restate.TerminalError("question is required")

    outbox = _outbox()
    emitter = AguiEmitter(outbox, run_id=run_id, thread_id=run_id)
    # revision is local but resets identically on replay for the same code path.
    revision = 0

    def snapshot(**extra: Any) -> dict[str, Any]:
        """Publish UI state via idempotent outbox only (not ctx.set — avoids nondeterminism)."""
        nonlocal revision
        revision += 1
        state = {
            "run_id": run_id,
            "question": question,
            "phase": extra.get("phase", "running"),
            "revision": revision,
            "synthesis_mode": settings.synthesis_mode,
            "mode": settings.mode,
            "awaiting_approval": bool(extra.get("awaiting_approval", False)),
            "steps": extra.get("steps", []),
            "sources": extra.get("sources", []),
            "outline": extra.get("outline", []),
            "dossier": extra.get("dossier"),
        }
        if "pages" in extra:
            state["pages"] = extra["pages"]
        if "approval" in extra:
            state["approval"] = extra["approval"]
        if "synthesis_mode" in extra:
            state["synthesis_mode"] = extra["synthesis_mode"]
        emitter.state_snapshot(state)
        # Durable phase marker — must stay deterministic across replays.
        ctx.set("phase", state["phase"])
        return state

    emitter.run_started()
    steps: list[dict[str, Any]] = []
    snapshot(phase="started", steps=steps)

    # --- search (single journaled step) ---
    async def do_search() -> dict[str, Any]:
        call_n = _bump("search")
        emitter.step_started("search", cache="fresh")
        provider = build_search_provider(settings)
        hits = await provider.search(question, max_results=max_sources)
        payload = {
            "hits": [h.as_dict() for h in hits],
            "invocation": call_n,
            "cache": "fresh",
        }
        emitter.step_finished("search", cache="fresh")
        emitter.custom(
            f"{run_id}:step:search:invocation",
            name="step_invocation",
            value={"step": "search", "invocation": call_n, "cache": "fresh"},
        )
        return payload

    search_result = await ctx.run_typed("search", do_search)
    sources = search_result["hits"]
    steps.append(
        {
            "name": "search",
            "cache": "fresh",
            "invocation": search_result["invocation"],
        }
    )
    outline = [f"{i+1}. {s['title']}" for i, s in enumerate(sources)]
    snapshot(phase="searched", steps=steps, sources=sources, outline=outline)

    # --- crawl each URL as its own journaled step ---
    pages: list[dict[str, Any]] = []
    for idx, source in enumerate(sources):
        url = source["url"]
        step_name = f"crawl_{idx}"

        async def do_crawl(u: str = url, sn: str = step_name) -> dict[str, Any]:
            call_n = _bump("crawl")
            emitter.step_started(sn, cache="fresh")
            provider = build_crawl_provider(settings)
            page = await provider.crawl(u)
            payload = {
                "page": page.as_dict(),
                "invocation": call_n,
                "cache": "fresh",
                "url": u,
            }
            emitter.step_finished(sn, cache="fresh")
            emitter.custom(
                f"{run_id}:step:{sn}:invocation",
                name="step_invocation",
                value={"step": sn, "url": u, "invocation": call_n, "cache": "fresh"},
            )
            return payload

        crawled = await ctx.run_typed(f"crawl:{idx}:{url}", do_crawl)
        pages.append(crawled["page"])
        steps.append(
            {
                "name": step_name,
                "url": url,
                "cache": "fresh",
                "invocation": crawled["invocation"],
            }
        )
        snapshot(
            phase="crawling",
            steps=steps,
            sources=sources,
            outline=outline,
            pages=pages,
        )

        # Durable pause after crawl_1 so demo_crash.sh can kill between journaled steps.
        crash_window = float(os.environ.get("DRA_CRASH_WINDOW_SECS", "0") or "0")
        if crash_window > 0 and idx == 1:
            await ctx.sleep(timedelta(seconds=crash_window), name="crash_demo_window")

    # --- HITL gate ---
    snapshot(
        phase="awaiting_approval",
        awaiting_approval=True,
        steps=steps,
        sources=sources,
        outline=outline,
        pages=pages,
    )
    emitter.hitl_interrupt(sources, outline)
    emitter.custom(
        f"{run_id}:hitl:waiting",
        name="hitl_status",
        value={"status": "waiting_for_approval"},
    )

    approval = await ctx.promise("approve_sources", type_hint=dict).value()
    steps.append({"name": "approve_sources", "cache": "fresh", "approval": approval})
    snapshot(
        phase="approved",
        awaiting_approval=False,
        steps=steps,
        sources=sources,
        outline=outline,
        pages=pages,
        approval=approval,
    )

    # --- synthesize ---
    async def do_synthesize() -> dict[str, Any]:
        call_n = _bump("synthesize")
        emitter.step_started("synthesize", cache="fresh")
        markdown, mode = await synthesize_dossier(
            question,
            sources,
            pages,
            api_key=settings.openai_api_key,
            model=settings.openai_model,
        )
        emitter.stream_text(markdown, message_id=f"{run_id}-dossier")
        emitter.step_finished("synthesize", cache="fresh")
        emitter.custom(
            f"{run_id}:step:synthesize:invocation",
            name="step_invocation",
            value={
                "step": "synthesize",
                "invocation": call_n,
                "cache": "fresh",
                "mode": mode,
            },
        )
        return {"markdown": markdown, "synthesis_mode": mode, "invocation": call_n}

    synth = await ctx.run_typed("synthesize", do_synthesize)
    steps.append(
        {
            "name": "synthesize",
            "cache": "fresh",
            "invocation": synth["invocation"],
            "synthesis_mode": synth["synthesis_mode"],
        }
    )
    final_state = snapshot(
        phase="finished",
        awaiting_approval=False,
        steps=steps,
        sources=sources,
        outline=outline,
        pages=pages,
        dossier=synth["markdown"],
        synthesis_mode=synth["synthesis_mode"],
    )
    emitter.run_finished(result={"synthesis_mode": synth["synthesis_mode"]})
    return {
        "run_id": run_id,
        "phase": "finished",
        "synthesis_mode": synth["synthesis_mode"],
        "dossier": synth["markdown"],
    }


@research_workflow.handler()
async def approve(ctx: WorkflowSharedContext, body: dict[str, Any] | None = None) -> dict[str, str]:
    """Resolve the HITL approve_sources promise."""
    payload = body or {"approved": True}
    await ctx.promise("approve_sources", type_hint=dict).resolve(payload)
    return {"status": "approved"}


@research_workflow.handler()
async def status(ctx: WorkflowSharedContext) -> dict[str, Any]:
    phase = await ctx.get("phase")
    run_id = ctx.key()
    state = _outbox().get_state(run_id) or {}
    if phase and not state.get("phase"):
        state["phase"] = phase
    return state or {"phase": phase or "unknown", "run_id": run_id}


counters_service = restate.Service("ResearchCounters")


@counters_service.handler()
async def get(ctx: restate.Context) -> dict[str, int]:
    return dict(INVOCATION_COUNTERS)


def build_restate_app():
    return restate.app([research_workflow, counters_service])
