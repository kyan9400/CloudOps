import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from app.continuous import monitor
from app.incidents import open_database, record_event
from app.synthetic import TransactionResult


def test_restart_during_incident(tmp_path, monkeypatch, capsys):
    path = tmp_path / "demo.sqlite3"
    outcomes = iter(["timeout"] * 3 + ["parcel_missing", "verified"])

    async def probe(client):
        return TransactionResult("SYN-demo", next(outcomes), 1.0)

    async def pause(seconds):
        pass

    monkeypatch.setattr("app.continuous.check_warehouse", probe)
    monkeypatch.setattr("app.continuous.asyncio.sleep", pause)
    for count in (3, 2):
        with closing(open_database(path)) as db:
            asyncio.run(monitor(None, 1, count, db=db, target="demo"))

    with closing(sqlite3.connect(path)) as db:
        rows = db.execute(
            "SELECT reason, failures, duration_seconds, recovered_at FROM incidents"
        ).fetchall()
    assert len(rows) == 1
    reason, failures, duration, recovered = rows[0]
    assert (reason, failures) == ("timeout", 4)
    assert duration >= 0 and recovered
    events = [line.split()[1] for line in capsys.readouterr().out.splitlines()]
    assert events == ["warning", "warning", "incident_opened", "ongoing", "recovered"]


def test_targets_and_duration(tmp_path):
    now = datetime.now(UTC)
    with closing(open_database(tmp_path / "demo.sqlite3")) as db:
        for target in ("a", "b"):
            record_event(db, target, "incident_opened", "timeout", 3, now)
        record_event(db, "a", "recovered", "verified", 0, now + timedelta(seconds=12))
        record_event(
            db, "a", "incident_opened", "parcel_missing", 3, now + timedelta(seconds=15)
        )
        assert db.execute(
            "SELECT target, duration_seconds FROM incidents ORDER BY id"
        ).fetchall() == [("a", 12), ("b", None), ("a", None)]
