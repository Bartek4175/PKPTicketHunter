"""SQLite persistence for watches and the last known availability (survives restarts)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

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
