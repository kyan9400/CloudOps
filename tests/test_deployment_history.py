import asyncio
import sqlite3
import urllib.error
from unittest.mock import Mock

import pytest
from httpx import ASGITransport, AsyncClient
from prometheus_client.parser import text_string_to_metric_families

from scripts import deployment_exporter as exporter
from scripts import deployment_history as history


def test_results_and_metrics(tmp_path, monkeypatch):
    db = tmp_path / "history.sqlite3"
    monkeypatch.setattr(exporter, "DB", db)
    sent = Mock()
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    monkeypatch.setattr(history, "notify", sent)
    history.initialize(db)

    async def get(path):
        async with AsyncClient(
            transport=ASGITransport(app=exporter.app), base_url="http://test"
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
            return response

    assert asyncio.run(get("/deployments")).json() == []
    assert not any(
        line.startswith("cloudops_last_deployment_duration_seconds ")
        for line in asyncio.run(get("/metrics")).text.splitlines()
    )
    with history.record(db, 1, 1, "abc", "ref"):
        pass
    with pytest.raises(RuntimeError), history.record(db, 2, 1, "abc", "ref"):
        raise RuntimeError
    with (
        pytest.raises(RuntimeError),
        history.record(db, 3, 1, "abc", "ref") as marker,
    ):
        marker.write_text("rolled_back")
        raise RuntimeError
    with history.record(db, 4, 1, "abc", "ref") as marker:
        marker.write_text("unchanged")
    with (
        pytest.raises(sqlite3.IntegrityError),
        history.record(db, 4, 1, "abc", "ref"),
    ):
        pass
    records = asyncio.run(get("/deployments")).json()
    assert {r["run"]: r["outcome"] for r in records} == {
        1: "success",
        2: "failed",
        3: "rolled_back",
        4: "unchanged",
    }
    assert sent.call_count == 3
    assert "ROLLED BACK" in sent.call_args.args[0]
    metrics = asyncio.run(get("/metrics")).text
    samples = [s for f in text_string_to_metric_families(metrics) for s in f.samples]
    assert {
        s.labels["outcome"]: s.value
        for s in samples
        if s.name == "cloudops_deployments_total"
    } == dict.fromkeys(history.OUTCOMES, 1)
    assert next(
        s.value
        for s in samples
        if s.name == "cloudops_deployment_duration_seconds_total"
    ) == pytest.approx(sum(r["duration"] for r in records if r["run"] != 4))


def test_interrupted_is_excluded(tmp_path, monkeypatch):
    db = tmp_path / "history.sqlite3"
    history.initialize(db)
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO deployments(run,attempt,revision,image,started,outcome) VALUES(1,1,'r','i',1,'running')"
        )
    history.recover_interrupted(db)
    assert history.recent(db)[0]["outcome"] == "interrupted"
    monkeypatch.setattr(exporter, "DB", db)
    assert not any(
        line.startswith("cloudops_last_deployment_duration_seconds ")
        for line in exporter.metrics().body.decode().splitlines()
    )


def test_notification_failure_is_private(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    monkeypatch.setattr(history, "SECRETS", tmp_path)
    (tmp_path / "telegram_token").write_text("private-token")
    (tmp_path / "telegram_chat").write_text("123")
    monkeypatch.setattr(
        history.urllib.request,
        "urlopen",
        Mock(side_effect=urllib.error.URLError("private-token")),
    )
    db = tmp_path / "test.sqlite3"
    with history.record(db, 1, 1, "abc", "ref"):
        pass
    assert history.recent(db)[0]["outcome"] == "success"
    assert capsys.readouterr().err == "Deployment notification failed\n"


@pytest.mark.parametrize("recipient", [123456, 654321])
def test_notification_receipt(tmp_path, monkeypatch, capsys, recipient):
    from io import BytesIO

    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    monkeypatch.setattr(history, "SECRETS", tmp_path)
    (tmp_path / "telegram_token").write_text("private-token")
    (tmp_path / "telegram_chat").write_text("123456")
    reply = b'{"ok":true,"result":{"chat":{"id":%d}}}' % recipient
    send = Mock(return_value=BytesIO(reply))
    monkeypatch.setattr(history.urllib.request, "urlopen", send)
    with history.record(tmp_path / "test.sqlite3", 42, 1, "abc", "ref"):
        pass
    send.assert_called_once()
    logs = capsys.readouterr()
    assert ("Telegram accepted deployment notification for run 42/1" in logs.out) == (
        recipient == 123456
    )
    for value in ("private-token", "123456", "654321"):
        assert value not in logs.out + logs.err
