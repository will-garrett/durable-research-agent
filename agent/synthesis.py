"""Cited Markdown dossier synthesis — live LLM or deterministic fallback."""

from __future__ import annotations

from typing import Any


def deterministic_dossier(
    question: str,
    sources: list[dict[str, Any]],
    pages: list[dict[str, Any]],
) -> str:
    lines = [
        "# Research Dossier",
        "",
        f"> Synthesis mode: **deterministic_fallback** (no LLM API key)",
        "",
        f"## Question",
        "",
        question.strip(),
        "",
        "## Executive summary",
        "",
        (
            "This dossier was produced by the crash-proof research workflow. "
            "Source discovery used SearXNG (or fixture), pages were crawled to Markdown, "
            "and a human approved the source list before synthesis."
        ),
        "",
        "## Findings",
        "",
    ]
    for i, page in enumerate(pages, start=1):
        excerpt = (page.get("markdown") or "").strip().splitlines()
        excerpt = [ln for ln in excerpt if ln.strip() and not ln.startswith("#")][:3]
        body = " ".join(excerpt) if excerpt else "(no excerpt)"
        lines.append(f"{i}. **{page.get('title') or page.get('url')}** — {body} [[S{i}]]")
        lines.append("")
    lines.extend(["## Outline", ""])
    for i, src in enumerate(sources, start=1):
        lines.append(f"- S{i}: {src.get('title')} — `{src.get('url')}`")
    lines.extend(["", "## Sources", ""])
    for i, src in enumerate(sources, start=1):
        lines.append(f"[S{i}]: {src.get('url')} \"{src.get('title')}\"")
    lines.append("")
    return "\n".join(lines)


async def live_llm_dossier(
    question: str,
    sources: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    api_key: str,
    model: str,
) -> str:
    from openai import AsyncOpenAI

    client = AsyncOpenAI(api_key=api_key)
    context_blocks = []
    for i, page in enumerate(pages, start=1):
        context_blocks.append(
            f"[S{i}] {page.get('title')} ({page.get('url')})\n{page.get('markdown', '')[:4000]}"
        )
    prompt = (
        "Write a concise cited Markdown research dossier. "
        "Use [[S1]] style citations that map to the sources. "
        "Start with a line: > Synthesis mode: **live_llm**\n\n"
        f"Question: {question}\n\nSources:\n" + "\n\n".join(context_blocks)
    )
    resp = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "You are a careful research synthesizer."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
    )
    text = resp.choices[0].message.content or ""
    if "Synthesis mode:" not in text:
        text = f"> Synthesis mode: **live_llm** ({model})\n\n" + text
    return text


async def synthesize_dossier(
    question: str,
    sources: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    api_key: str | None = None,
    model: str = "gpt-4o-mini",
) -> tuple[str, str]:
    """Return (markdown, synthesis_mode)."""
    if api_key:
        md = await live_llm_dossier(
            question, sources, pages, api_key=api_key, model=model
        )
        return md, "live_llm"
    return deterministic_dossier(question, sources, pages), "deterministic_fallback"
