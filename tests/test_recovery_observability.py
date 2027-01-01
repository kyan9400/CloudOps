import json
from unittest.mock import Mock

import pytest
from prometheus_client.parser import text_string_to_metric_families

from scripts import deployment_exporter as exporter
from scripts import deployment_history as history


def evidence(path, status="verified"):
    path.mkdir(parents=True)
    (path / "baseline.json").write_text('{"p95_ms":22}')
    (path / "stage-10.json").write_text(
        '{"p95_ms":566,"diagnosis":"candidate_suspected"}'
    )
    samples = [
        {"p95_ms": n, "diagnosis": "within_limits", "failures": []} for n in (17, 13)
    ]
    if status == "degraded":
        samples.append(
            {
                "p95_ms": 199,
                "diagnosis": "host_pressure_suspected",
                "failures": ["slow"],
            }
        )
        samples[0] = samples[-1]
    (path / "recovery-report.json").write_text(
        json.dumps({"status": status, "samples": samples})
    )


def test_agent_and_drill_are_separate(tmp_path, monkeypatch):
    db = tmp_path / "deployments.sqlite3"
    monkeypatch.setattr(exporter, "DB", db)
    hook = Mock()
    monkeypatch.setattr(history, "notify", hook)
    monkeypatch.setenv("CLOUDOPS_DEPLOY_TELEGRAM", "1")
    evidence(tmp_path / "releases/11-2")
    drill = tmp_path / "perf-drill-demo"
    evidence(drill, "degraded")
    (drill / "result").write_text("rolled_back")
    with (
        pytest.raises(RuntimeError),
        history.record(db, 11, 2, "abc", "image") as marker,
    ):
        marker.write_text("rolled_back")
        raise RuntimeError
    hook.assert_called_once()
    msg = hook.call_args.args[0]
    for word in ["Verified", "Candidate suspected", "566.0 ms", "13.0 ms", "10%"]:
        assert word in msg
    metrics = exporter.metrics().body.decode()
    samples = [s for f in text_string_to_metric_families(metrics) for s in f.samples]
    statuses = {
        s.labels["scope"]: s.labels["status"]
        for s in samples
        if s.name == "cloudops_rollback_info"
    }
    assert statuses == {"agent": "Verified", "drill": "Degraded"}
    assert "Host pressure suspected" in metrics


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "[]",
        '{"status":"verified","samples":[]}',
        '{"status":"verified","samples":[{},{}]}',
    ],
)
def test_no_false_recovery(tmp_path, raw):
    (tmp_path / "recovery-report.json").write_text(raw)
    (tmp_path / "stage-10.json").write_text('{"diagnosis":"untrusted","p95_ms":NaN}')
    result = history.rollback_summary(tmp_path)
    assert result["status"] == "Unverified"
    assert "untrusted" not in str(result)
    assert result["candidate"] is None


def test_dashboard_queries_match_exporter(tmp_path, monkeypatch):
    from pathlib import Path

    db = tmp_path / "deployments.sqlite3"
    monkeypatch.setattr(exporter, "DB", db)
    history.initialize(db)
    assert "cloudops_rollback_info{" not in exporter.metrics().body.decode()
    drill = tmp_path / "perf-drill-sample"
    evidence(drill)
    (drill / "result").write_text("rolled_back")
    names = {
        s.name
        for f in text_string_to_metric_families(exporter.metrics().body.decode())
        for s in f.samples
    }
    dashboard = json.loads(Path("monitoring/deployments.json").read_text())
    queries = [
        t["expr"]
        for panel in dashboard["panels"]
        for t in panel.get("targets", [])
        if t["expr"].startswith("cloudops_rollback_")
    ]
    for scope in ("agent", "drill"):
        selected = [q for q in queries if f'scope="{scope}"' in q]
        assert len(selected) == 8
        assert all(q.split("{")[0] in names for q in selected)
