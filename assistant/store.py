"""Incidents in SQLite. One row per alert firing (fingerprint + start time)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT NOT NULL UNIQUE,
  alertname TEXT NOT NULL,
  severity TEXT NOT NULL,
  namespace TEXT NOT NULL,
  summary TEXT NOT NULL,
  status TEXT NOT NULL,            -- firing | resolved
  started_at TEXT,
  resolved_at TEXT,
  analysis TEXT,
  analysis_source TEXT,
  model TEXT,
  evidence TEXT,
  notified INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS incidents_created ON incidents (created_at DESC);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    def open_incident(self, key: str, alertname: str, severity: str, namespace: str,
                      summary: str, started_at: str | None) -> int | None:
        """Insert a new firing incident. Returns its id, or None if it already exists."""
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO incidents (key, alertname, severity, namespace, summary, status, started_at, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'firing', ?, ?)",
                (key, alertname, severity, namespace, summary, started_at, _now()),
            )
            return cur.lastrowid if cur.rowcount else None

    def save_analysis(self, incident_id: int, analysis: str, source: str, model: str, evidence: str, notified: bool) -> None:
        with self._lock, self._db:
            self._db.execute(
                "UPDATE incidents SET analysis=?, analysis_source=?, model=?, evidence=?, notified=? WHERE id=?",
                (analysis, source, model, evidence, int(notified), incident_id),
            )

    def resolve(self, key: str, resolved_at: str | None) -> dict | None:
        """Mark a firing incident resolved. Returns the row if it changed."""
        with self._lock, self._db:
            cur = self._db.execute(
                "UPDATE incidents SET status='resolved', resolved_at=? WHERE key=? AND status='firing'",
                (resolved_at or _now(), key),
            )
            if not cur.rowcount:
                return None
            row = self._db.execute("SELECT * FROM incidents WHERE key=?", (key,)).fetchone()
            return dict(row)

    def list(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get(self, incident_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
        return dict(row) if row else None

    def ping(self) -> None:
        with self._lock:
            self._db.execute("SELECT 1")

    def dumps(self) -> str:
        return json.dumps(self.list(), default=str)
