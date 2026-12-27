import asyncio
from contextlib import closing

from prometheus_client import generate_latest

from app.continuous import monitor
from app.incidents import open_database
from app.metrics import MonitorMetrics
from app.synthetic import TransactionResult


def test_metrics_during_incident(monkeypatch):
    metrics = MonitorMetrics()
    sample = metrics.registry.get_sample_value
    outcomes = iter(["timeout", "timeout", "parcel_missing", "verified"])

    async def probe(client):
        return TransactionResult("SYN-private", next(outcomes), 250)

    async def pause(seconds):
        if sample("cloudops_transactions_total", {"result": "failure"}) == 3:
            assert sample("cloudops_incident_active") == 1
            assert sample("cloudops_last_transaction_success") == 0

    monkeypatch.setattr("app.continuous.check_warehouse", probe)
    monkeypatch.setattr("app.continuous.asyncio.sleep", pause)
    with closing(open_database(":memory:")) as db:
        asyncio.run(monitor(None, 1, 4, metrics=metrics, db=db))
    assert sample("cloudops_recovery_duration_seconds_count") == 1
    assert sample("cloudops_transactions_total", {"result": "success"}) == 1
    assert sample("cloudops_transactions_total", {"result": "failure"}) == 3
    assert sample("cloudops_transaction_duration_seconds_sum") == 1
    assert sample("cloudops_incident_active") == 0
    assert sample("cloudops_last_transaction_success") == 1
    assert b"SYN-private" not in generate_latest(metrics.registry)
