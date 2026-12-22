"""AG-UI protocol event builders + outbox-backed emitter with cache/resume badges."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from ag_ui.core import (
    CustomEvent,
    EventType,
    RunFinishedEvent,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)

from agent.outbox import EventOutbox


def _model_dump(event: Any) -> dict[str, Any]:
    if hasattr(event, "model_dump"):
        return event.model_dump(by_alias=True, exclude_none=True, mode="json")
    return dict(event)


class AguiEmitter:
    """Emit AG-UI events once per deterministic event_key into the outbox."""

    def __init__(self, outbox: EventOutbox, run_id: str, thread_id: str | None = None) -> None:
        self.outbox = outbox
        self.run_id = run_id
        self.thread_id = thread_id or run_id

    def emit(self, event_key: str, event: Any) -> bool:
        payload = _model_dump(event)
        if "type" not in payload and hasattr(event, "type"):
            payload["type"] = getattr(event.type, "value", event.type)
        return self.outbox.append(self.run_id, event_key, payload)

    def run_started(self) -> bool:
        return self.emit(
            f"{self.run_id}:run_started",
            RunStartedEvent(
                type=EventType.RUN_STARTED,
                thread_id=self.thread_id,
                run_id=self.run_id,
            ),
        )

    def run_finished(self, result: Any = None) -> bool:
        return self.emit(
            f"{self.run_id}:run_finished",
            RunFinishedEvent(
                type=EventType.RUN_FINISHED,
                thread_id=self.thread_id,
                run_id=self.run_id,
                result=result,
                outcome=RunFinishedSuccessOutcome(),
            ),
        )

    def step_started(self, step_name: str, *, cache: str = "fresh") -> bool:
        key = f"{self.run_id}:step:{step_name}:started"
        appended = self.emit(
            key,
            StepStartedEvent(type=EventType.STEP_STARTED, step_name=step_name),
        )
        self.custom(
            f"{self.run_id}:step:{step_name}:badge",
            name="cache_badge",
            value={"step": step_name, "cache": cache, "fresh": cache == "fresh"},
        )
        return appended

    def step_finished(self, step_name: str, *, cache: str = "fresh") -> bool:
        key = f"{self.run_id}:step:{step_name}:finished"
        return self.emit(
            key,
            StepFinishedEvent(type=EventType.STEP_FINISHED, step_name=step_name),
        )

    def state_snapshot(self, state: dict[str, Any]) -> bool:
        self.outbox.put_state(self.run_id, state)
        return self.emit(
            f"{self.run_id}:state:{state.get('phase', 'unknown')}:{state.get('revision', 0)}",
            StateSnapshotEvent(type=EventType.STATE_SNAPSHOT, snapshot=state),
        )

    def custom(self, event_key: str, *, name: str, value: Any) -> bool:
        return self.emit(
            event_key,
            CustomEvent(type=EventType.CUSTOM, name=name, value=value),
        )

    def hitl_interrupt(self, sources: list[dict[str, Any]], outline: list[str]) -> bool:
        return self.custom(
            f"{self.run_id}:hitl:approve_sources",
            name="hitl_approve_sources",
            value={
                "interrupt_id": f"{self.run_id}:approve_sources",
                "title": "Approve Sources",
                "sources": sources,
                "outline": outline,
            },
        )

    def stream_text(self, text: str, *, message_id: str | None = None) -> str:
        mid = message_id or str(uuid4())
        self.emit(
            f"{self.run_id}:msg:{mid}:start",
            TextMessageStartEvent(
                type=EventType.TEXT_MESSAGE_START,
                message_id=mid,
                role="assistant",
            ),
        )
        # Chunk for nicer streaming UX; still keyed once.
        chunk_size = 240
        for i in range(0, len(text), chunk_size):
            delta = text[i : i + chunk_size]
            self.emit(
                f"{self.run_id}:msg:{mid}:content:{i}",
                TextMessageContentEvent(
                    type=EventType.TEXT_MESSAGE_CONTENT,
                    message_id=mid,
                    delta=delta,
                ),
            )
        self.emit(
            f"{self.run_id}:msg:{mid}:end",
            TextMessageEndEvent(type=EventType.TEXT_MESSAGE_END, message_id=mid),
        )
        return mid


def snapshot_for_client(outbox: EventOutbox, run_id: str) -> dict[str, Any]:
    """Build a rehydration payload: latest state + all events."""
    state = outbox.get_state(run_id) or {
        "run_id": run_id,
        "phase": "unknown",
        "steps": [],
        "awaiting_approval": False,
    }
    events = outbox.list_events(run_id)
    return {"state": state, "events": events}
