"""SQLite persistence: watches, their last known availability and the seat history (survives restarts)."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from pkp_ticket_hunter.history import SeatEvent, SeatEventKind, SeatSnapshot
from pkp_ticket_hunter.watches import Watch

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    definition TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS watch_state (
    watch_id INTEGER PRIMARY KEY REFERENCES watches(id) ON DELETE CASCADE,
    available_connection_keys TEXT NOT NULL
);
"""


class WatchRepository:
    def __init__(self, database_path: Path) -> None:
        self._connection = sqlite3.connect(database_path)
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.executescript(_SCHEMA)

    def close(self) -> None:
        self._connection.close()

    def add(self, watch: Watch) -> Watch:
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO watches (chat_id, definition) VALUES (?, ?)",
                (watch.chat_id, json.dumps(watch.to_dict(), ensure_ascii=False)),
            )
        return watch.with_id(cursor.lastrowid)

    def list_all(self) -> list[Watch]:
        rows = self._connection.execute("SELECT id, definition FROM watches ORDER BY id").fetchall()
        return [Watch.from_dict(json.loads(definition), watch_id) for watch_id, definition in rows]

    def list_for_chat(self, chat_id: int) -> list[Watch]:
        return [watch for watch in self.list_all() if watch.chat_id == chat_id]

    def get(self, watch_id: int) -> Watch | None:
        row = self._connection.execute("SELECT definition FROM watches WHERE id = ?", (watch_id,)).fetchone()
        return Watch.from_dict(json.loads(row[0]), watch_id) if row else None

    def delete(self, watch_id: int) -> None:
        with self._connection:
            self._connection.execute("DELETE FROM watches WHERE id = ?", (watch_id,))

    def get_available_keys(self, watch_id: int) -> set[str]:
        row = self._connection.execute(
            "SELECT available_connection_keys FROM watch_state WHERE watch_id = ?", (watch_id,)
        ).fetchone()
        return set(json.loads(row[0])) if row else set()

    def set_available_keys(self, watch_id: int, keys: set[str]) -> None:
        with self._connection:
            self._connection.execute(
                "INSERT INTO watch_state (watch_id, available_connection_keys) VALUES (?, ?) "
                "ON CONFLICT(watch_id) DO UPDATE SET available_connection_keys = excluded.available_connection_keys",
                (watch_id, json.dumps(sorted(keys))),
            )


# A seat change seen again within this window (via another connection with the same train) is a duplicate.
DUPLICATE_EVENT_WINDOW = timedelta(minutes=15)

_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS seat_snapshots (
    snapshot_key TEXT PRIMARY KEY,
    departure TEXT NOT NULL,
    seats TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seat_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    train_nr INTEGER NOT NULL,
    departure TEXT NOT NULL,
    seat_key TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS seat_events_observed_at ON seat_events (observed_at);
CREATE INDEX IF NOT EXISTS seat_events_seat ON seat_events (train_nr, seat_key);
"""


class SeatHistoryRepository:
    """Last seat snapshot per train/class/route and the stream of detected seat events."""

    def __init__(self, database_path: Path) -> None:
        self._connection = sqlite3.connect(database_path)
        self._connection.executescript(_HISTORY_SCHEMA)

    def close(self) -> None:
        self._connection.close()

    def get_snapshot(self, snapshot_key: str) -> SeatSnapshot:
        row = self._connection.execute(
            "SELECT seats FROM seat_snapshots WHERE snapshot_key = ?", (snapshot_key,)
        ).fetchone()
        return {key: tuple(value) for key, value in json.loads(row[0]).items()} if row else {}

    def save_observation(
        self, snapshot_key: str, departure: datetime, snapshot: SeatSnapshot, events: list[SeatEvent]
    ) -> None:
        with self._connection:
            self._connection.execute(
                "INSERT INTO seat_snapshots (snapshot_key, departure, seats) VALUES (?, ?, ?) "
                "ON CONFLICT(snapshot_key) DO UPDATE SET seats = excluded.seats",
                (snapshot_key, departure.isoformat(), json.dumps(snapshot)),
            )
            for event in events:
                self._insert_event_once(event)

    def _insert_event_once(self, event: SeatEvent) -> None:
        """The same train is often part of several watched connections; record each seat change only once."""
        values = (event.kind.value, event.train_nr, event.departure.isoformat(), event.seat_key)
        recent = (event.observed_at - DUPLICATE_EVENT_WINDOW).isoformat()
        self._connection.execute(
            "INSERT INTO seat_events (kind, train_nr, departure, seat_key, observed_at) "
            "SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM seat_events "
            "WHERE kind = ? AND train_nr = ? AND departure = ? AND seat_key = ? AND observed_at >= ?)",
            (*values, event.observed_at.isoformat(), *values, recent),
        )

    def delete_snapshots_departed_before(self, moment: datetime) -> None:
        # ISO timestamps compare as text; around DST changes this is off by an hour at most, fine for cleanup.
        with self._connection:
            self._connection.execute("DELETE FROM seat_snapshots WHERE departure < ?", (moment.isoformat(),))

    def delete_events_observed_before(self, moment: datetime) -> None:
        with self._connection:
            self._connection.execute("DELETE FROM seat_events WHERE observed_at < ?", (moment.isoformat(),))

    def list_events(self) -> list[SeatEvent]:
        rows = self._connection.execute(
            "SELECT kind, train_nr, departure, seat_key, observed_at FROM seat_events ORDER BY observed_at, id"
        ).fetchall()
        return [
            SeatEvent(
                kind=SeatEventKind(kind),
                train_nr=train_nr,
                departure=datetime.fromisoformat(departure),
                seat_key=seat_key,
                observed_at=datetime.fromisoformat(observed_at),
            )
            for kind, train_nr, departure, seat_key, observed_at in rows
        ]
