import csv
import json
import time
from unittest.mock import Mock

import pytest

from scripts import deployment_exporter as exporter
from scripts import soak


@pytest.mark.parametrize(
    "key,value",
    [
        ("SOAK_SECONDS", "29"),
        ("SOAK_SECONDS", "3601"),
        ("SOAK_RPS", "41"),
        ("SOAK_RPS", "0"),
    ],
)
def test_bounds_before_network(monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        soak.main()


@pytest.mark.parametrize(
    "slot,status,body",
    [
        ("blue", 200, b'{"status":"ok"}'),
        ("green", 503, b"{}"),
        ("green", 200, b'{"status":"down"}'),
    ],
)
def test_response_guards(monkeypatch, slot, status, body):
    conn = Mock()
    response = conn.getresponse.return_value
    response.getheader.return_value = slot
    response.status = status
    response.read.return_value = body
    monkeypatch.setattr(soak.http.client, "HTTPConnection", Mock(return_value=conn))
    with pytest.raises(RuntimeError):
        soak.request("green")
    conn.close.assert_called_once()


def test_restart_is_recorded(tmp_path, monkeypatch):
    path = tmp_path / "soak.json"
    monkeypatch.setattr(soak, "SNAPSHOT", path)
    with pytest.raises(RuntimeError, match="restarted"):
        soak.verify_containers(
            {"app": ("a", "before", 0)}, {"app": ("a", "after", 1)}, {}
        )
    assert json.loads(path.read_text())["app_restarts"] == 1


def test_exporter_only_reads_fresh_allowed_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "DB", tmp_path / "deployments.sqlite3")
    collector = exporter.SoakMetrics()
    path = tmp_path / "soak.json"
    assert not list(collector.collect())
    for invalid in [
        "invalid",
        "[]",
        json.dumps({"timestamp": time.time() - 60, "rps": 8}),
    ]:
        path.write_text(invalid)
        assert not list(collector.collect())
    path.write_text(
        json.dumps({"timestamp": time.time(), "rps": 15, "app_ram": "bad", "other": 42})
    )
    metrics = {m.name: m.samples[0].value for m in collector.collect()}
    assert set(metrics) == {"cloudops_soak_timestamp", "cloudops_soak_rps"}
    assert metrics["cloudops_soak_rps"] == 15


def test_verify_rejects_previous_run(monkeypatch):
    monkeypatch.setattr(
        soak, "grafana", lambda _: {"data": {"result": [{"value": [0, "123"]}]}}
    )
    monkeypatch.setattr(soak.time, "sleep", lambda _: None)
    soak.verify_metrics(123)
    with pytest.raises(RuntimeError, match="Grafana"):
        soak.verify_metrics(124)


def test_report_uses_individual_latencies(tmp_path):
    row = {"app_cpu": 10, "proxy_cpu": 2, "app_ram": 12, "proxy_ram": 4}
    row["timestamp"] = 140
    times = [100] + [2] * 19
    soak.report(
        tmp_path,
        100,
        "blue",
        "demo",
        1,
        30,
        [row],
        times,
        {"errors": 1, "skipped": 9},
        "FAIL",
    )
    report = (tmp_path / "report.md").read_text()
    assert "FAIL" in report and "p95 2 ms" in report
    assert "Errors 1" in report and "Skipped 9" in report
    assert "0.50 successful requests/s" in report
    assert "from=100000" in report
    assert json.loads((tmp_path / "latencies-ms.json").read_text()) == times
    with (tmp_path / "samples.csv").open() as file:
        assert next(csv.DictReader(file))["proxy_ram"] == "4"
