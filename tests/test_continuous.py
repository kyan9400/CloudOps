import asyncio

from app.continuous import monitor
from app.synthetic import TransactionResult


def test_monitor_transitions(monkeypatch, capsys):
    outcomes = iter(
        [
            "timeout",
            "verified",
            "timeout",
            "timeout",
            "parcel_missing",
            "parcel_missing",
            "verified",
            "verified",
        ]
    )
    delays = []

    async def probe(client):
        return TransactionResult("SYN-demo", next(outcomes), 3.0)

    async def pause(seconds):
        delays.append(seconds)

    monkeypatch.setattr("app.continuous.check_warehouse", probe)
    monkeypatch.setattr("app.continuous.asyncio.sleep", pause)
    asyncio.run(monitor(None, interval=7, count=8))
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[1] for line in lines] == [
        "warning",
        "healthy",
        "warning",
        "warning",
        "incident_opened",
        "ongoing",
        "recovered",
        "healthy",
    ]
    assert "parcel_missing" in lines[4]
    assert delays == [7] * 7
