"""Persist one row per automatic deployment attempt. Times are UTC epoch seconds."""

import json
import os
import sqlite3
import sys
import tempfile
import time
import urllib.request
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / ".cloudops-history" / "deployments.sqlite3"
SECRETS = ROOT / ".cloudops-secrets"
OUTCOMES = ("success", "failed", "rolled_back")


def initialize(db):
    db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS deployments (
            run INTEGER, attempt INTEGER, revision TEXT NOT NULL, image TEXT NOT NULL,
            started REAL NOT NULL, finished REAL, duration REAL, outcome TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'agent', PRIMARY KEY(run, attempt))""")


def recover_interrupted(db):
    # Only the agent holding the exclusive lock can mark abandoned attempts.
    initialize(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE deployments SET outcome='interrupted' WHERE outcome='running'"
        )


def read(db):
    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def recent(db):
    with closing(read(db)) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM deployments ORDER BY started DESC LIMIT 20"
            )
        ]


def notify(text):
    """Keep bot URLs, IDs and API error details out of the system journal."""
    try:
        token = (SECRETS / "telegram_token").read_text().strip()
        chat = int((SECRETS / "telegram_chat").read_text().strip())
        data = json.dumps(
            {
                "chat_id": chat,
                "text": text,
                "link_preview_options": {"is_disabled": True},
            }
        ).encode()
        request = urllib.request.Request(
            "https://api.telegram.org/bot" + token + "/sendMessage",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.load(response)
            if result.get("ok") and result["result"]["chat"]["id"] == chat:
                return True
    except (OSError, ValueError, TypeError, KeyError):
        pass
    print("Deployment notification failed", file=sys.stderr)
    return False


@contextmanager
def record(db, run, attempt, revision, image, *, drill=False):
    initialize(db)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            """INSERT INTO deployments
            (run,attempt,revision,image,started,outcome,source) VALUES(?,?,?,?,?,'running',?)""",
            (
                run,
                attempt,
                revision,
                image,
                time.time(),
                "local rollback drill" if drill else "agent",
            ),
        )
    with tempfile.TemporaryDirectory(dir=db.parent) as directory:
        marker = Path(directory) / "result"
        start = time.monotonic()
        outcome = "failed"
        try:
            yield marker
            outcome = "success"
        finally:
            elapsed = time.monotonic() - start
            if marker.exists():
                status = marker.read_text().strip()
                if status == "rolled_back" and outcome == "failed":
                    outcome = status
                if status == "unchanged" and outcome == "success":
                    outcome = status
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(
                    """UPDATE deployments SET finished=?, duration=?, outcome=?
                    WHERE run=? AND attempt=?""",
                    (time.time(), elapsed, outcome, run, attempt),
                )
            if outcome in OUTCOMES and os.getenv("CLOUDOPS_DEPLOY_TELEGRAM") == "1":
                status = outcome.replace("_", " ").upper()
                if drill:
                    message = (
                        f"[LOCAL ROLLBACK DRILL] {status}\n"
                        f"Candidate {revision[:12]} · {elapsed:.1f} s\n"
                        "Intentional version mismatch test"
                    )
                else:
                    message = (
                        f"CloudOps deployment · {status}\n"
                        f"main · {revision[:12]} · {elapsed:.1f} s\n"
                        f"https://github.com/kyan9400/CloudOps/actions/runs/{run}"
                    )
                accepted = notify(message)
                if accepted:
                    print(
                        f"Telegram accepted deployment notification for run {run}/{attempt}"
                    )


if __name__ == "__main__":
    initialize(DB)
    print(
        "Started UTC          Outcome       Seconds  Commit        Run/attempt       Source"
    )
    for row in recent(DB):
        stamp = datetime.fromtimestamp(row["started"], UTC).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        seconds = "—" if row["duration"] is None else f"{row['duration']:.2f}"
        print(
            f"{stamp}  {row['outcome']:<12} {seconds:>7}  {row['revision'][:12]}  "
            f"{row['run']}/{row['attempt']}   {row['source']}"
        )
