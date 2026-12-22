"""AG-UI outbox dedupe + event framing."""

from __future__ import annotations

from pathlib import Path

from agent.events import AguiEmitter, snapshot_for_client
from agent.outbox import EventOutbox


def test_outbox_idempotent_keys(tmp_path: Path) -> None:
    box = EventOutbox(tmp_path / "outbox.sqlite3")
    assert box.append("run1", "a", {"type": "CUSTOM", "n": 1}) is True
    assert box.append("run1", "a", {"type": "CUSTOM", "n": 2}) is False
    events = box.list_events("run1")
    assert len(events) == 1
    assert events[0]["n"] == 1


def test_emitter_step_events_are_keyed(tmp_path: Path) -> None:
    box = EventOutbox(tmp_path / "outbox.sqlite3")
    em = AguiEmitter(box, run_id="run-xyz")
    assert em.run_started() is True
    assert em.run_started() is False
    assert em.step_started("search", cache="fresh") is True
    assert em.step_started("search", cache="fresh") is False
    assert em.step_finished("search") is True
    types = [e["type"] for e in box.list_events("run-xyz")]
    assert "RUN_STARTED" in types
    assert "STEP_STARTED" in types
    assert "STEP_FINISHED" in types
    assert "CUSTOM" in types  # cache badge


def test_state_snapshot_rehydrate(tmp_path: Path) -> None:
    box = EventOutbox(tmp_path / "outbox.sqlite3")
    em = AguiEmitter(box, run_id="run-hitl")
    em.state_snapshot(
        {
            "run_id": "run-hitl",
            "phase": "awaiting_approval",
            "awaiting_approval": True,
            "revision": 1,
            "sources": [{"title": "A", "url": "https://example.com/a"}],
            "outline": ["1. A"],
        }
    )
    em.hitl_interrupt(
        [{"title": "A", "url": "https://example.com/a"}],
        ["1. A"],
    )
    snap = snapshot_for_client(box, "run-hitl")
    assert snap["state"]["awaiting_approval"] is True
    assert snap["state"]["sources"][0]["url"].endswith("/a")
    assert any(e.get("name") == "hitl_approve_sources" for e in snap["events"])
