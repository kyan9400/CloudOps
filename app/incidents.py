"""SQLite history for the local warehouse monitor."""

import sqlite3
from datetime import datetime
from pathlib import Path


def open_database(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY,
                target TEXT NOT NULL,
                reason TEXT NOT NULL,
                detected_at TEXT NOT NULL,
                failures INTEGER NOT NULL,
                recovered_at TEXT,
                duration_seconds REAL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_open_per_target
            ON incidents(target) WHERE recovered_at IS NULL;
        """)
    except sqlite3.Error:
        db.close()
        raise
    return db


def open_failures(db: sqlite3.Connection, target: str) -> int:
    row = db.execute(
        "SELECT failures FROM incidents WHERE target = ? AND recovered_at IS NULL",
        (target,),
    ).fetchone()
    return row[0] if row else 0


def record_event(
    db: sqlite3.Connection,
    target: str,
    event: str,
    reason: str,
    failures: int,
    now: datetime,
) -> float | None:
    with db:
        if event == "incident_opened":
            db.execute(
                "INSERT INTO incidents (target, reason, detected_at, failures) VALUES (?, ?, ?, ?)",
                (target, reason, now.isoformat(), failures),
            )
        elif event == "ongoing":
            db.execute(
                "UPDATE incidents SET failures = failures + 1 WHERE target = ? AND recovered_at IS NULL",
                (target,),
            )
        elif event == "recovered":
            row = db.execute(
                "SELECT id, detected_at FROM incidents WHERE target = ? AND recovered_at IS NULL",
                (target,),
            ).fetchone()
            if row:
                duration = (now - datetime.fromisoformat(row[1])).total_seconds()
                db.execute(
                    "UPDATE incidents SET recovered_at = ?, duration_seconds = ? WHERE id = ?",
                    (now.isoformat(), duration, row[0]),
                )
                return duration
    return None
