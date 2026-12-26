import asyncio
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.incidents import open_database, record_event
from app.main import app


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "history.sqlite3"
    monkeypatch.setenv("CLOUDOPS_DB", str(path))
    return path


def get(path):
    async def request():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get(path)

    return asyncio.run(request())


def test_history_and_active(database):
    now = datetime.now(UTC)
    with closing(open_database(database)) as db:
        assert get("/incidents").json() == []
        record_event(db, "a", "incident_opened", "timeout", 3, now)
        record_event(db, "a", "recovered", "verified", 0, now + timedelta(seconds=8))
        record_event(
            db, "b", "incident_opened", "parcel_missing", 3, now + timedelta(seconds=10)
        )

    history = get("/incidents")
    assert history.status_code == 200
    active, closed = history.json()
    assert active["target"] == "b" and active["recovered_at"] is None
    assert closed["duration_seconds"] == 8
    assert get("/incidents/active").json() == [active]
    assert get("/incidents/1").json() == closed
    assert get("/incidents?limit=1&offset=1").json() == [closed]


def test_unknown_and_invalid(database):
    with closing(open_database(database)):
        assert get("/incidents/999").status_code == 404
        for path in (
            "/incidents/0",
            "/incidents/abc",
            "/incidents?limit=101",
            "/incidents?offset=-1",
        ):
            assert get(path).status_code == 422


def test_unavailable_history(database):
    assert get("/incidents").status_code == 503
    assert not database.exists()
    assert get("/health").status_code == 200
