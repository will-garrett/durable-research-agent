"""Append-only event outbox keyed by (run_id, event_key) for replay-safe AG-UI emission."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterator


class EventOutbox:
    """SQLite-backed outbox. Inserts are idempotent on (run_id, event_key)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    UNIQUE(run_id, event_key)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS run_state (
                    run_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def append(self, run_id: str, event_key: str, event: dict[str, Any]) -> bool:
        """Insert event if key is new. Returns True when freshly appended."""
        payload = json.dumps(event, separators=(",", ":"), default=str)
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO events (run_id, event_key, event_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (run_id, event_key, payload, time.time()),
            )
            conn.commit()
            return cur.rowcount == 1

    def list_events(self, run_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, event_key, event_json FROM events
                WHERE run_id = ? AND id > ?
                ORDER BY id ASC
                """,
                (run_id, after_id),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            event = json.loads(row["event_json"])
            event["_outbox_id"] = row["id"]
            event["_event_key"] = row["event_key"]
            out.append(event)
        return out

    def put_state(self, run_id: str, state: dict[str, Any]) -> None:
        payload = json.dumps(state, separators=(",", ":"), default=str)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO run_state (run_id, state_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    state_json = excluded.state_json,
                    updated_at = excluded.updated_at
                """,
                (run_id, payload, time.time()),
            )
            conn.commit()

    def get_state(self, run_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT state_json FROM run_state WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["state_json"])

    def watch(self, run_id: str, after_id: int = 0, poll_s: float = 0.2) -> Iterator[dict[str, Any]]:
        cursor = after_id
        while True:
            batch = self.list_events(run_id, after_id=cursor)
            for event in batch:
                cursor = int(event["_outbox_id"])
                yield event
            time.sleep(poll_s)
