import json
from unittest.mock import Mock

import pytest

from scripts import recovery as r
from scripts.pressure import diagnose, pressure


def sample(latency=10, cpu=1, memory=0, **extra):
    return {
        "workload": "health",
        "run": "run",
        "image": "original",
        "p95_ms": latency,
        "rate": 15,
        "duration": 30,
        "rps": 15,
        "pressure": {"cpu": cpu, "memory": memory},
        **extra,
    }


def test_pressure():
    assert pressure((5, 100, 200), (15, 5000100, 500200)) == {"cpu": 50, "memory": 5}
    assert pressure(None, None) is None
    assert pressure((1, 20, 30), (3, 10, 40)) is None


@pytest.mark.parametrize(
    "control,cpu,expected",
    [
        (10, 1, "candidate_suspected"),
        (100, 70, "host_pressure_suspected"),
        (50, 70, "mixed"),
        (10, 70, "mixed"),
        (50, 1, "inconclusive"),
        (None, 1, "inconclusive"),
        (10, None, "inconclusive"),
    ],
)
def test_compare_slots(control, cpu, expected):
    stage = sample(100, cpu, original_p95_ms=control)
    if cpu is None:
        stage["pressure"] = None
    assert diagnose(sample(), stage, ["latency"]) == expected


@pytest.mark.parametrize(
    "values,expected",
    [
        ([10, 10], "verified"),
        ([90, 10, 10], "verified"),
        ([10, 90, 10], "degraded"),
        ([90, 90, 90], "degraded"),
    ],
)
def test_recovery(tmp_path, monkeypatch, values, expected):
    (tmp_path / "baseline.json").write_text(json.dumps(sample()))
    monkeypatch.setattr(r.soak, "request", Mock())
    monkeypatch.setattr(r.soak, "inspect", Mock(return_value="stable"))
    monkeypatch.setattr(
        r.performance, "run", Mock(side_effect=[(None, sample(n, 80)) for n in values])
    )
    r.verify(tmp_path, "green")
    data = json.loads((tmp_path / "recovery-report.json").read_text())
    assert data["status"] == expected
    assert len(data["samples"]) == len(values)
    if expected == "degraded":
        assert data["samples"][1]["diagnosis"] == "host_pressure_suspected"


def test_missing_metrics(tmp_path, monkeypatch):
    (tmp_path / "baseline.json").write_text(json.dumps(sample()))
    monkeypatch.setattr(r.soak, "request", Mock(side_effect=RuntimeError("bad route")))
    r.verify(tmp_path, "green")
    assert (
        json.loads((tmp_path / "recovery-report.json").read_text())["status"]
        == "unverified"
    )


def test_memory_pressure():
    assert (
        diagnose(sample(), sample(50, memory=5), ["latency"])
        == "host_pressure_suspected"
    )


@pytest.mark.parametrize("change", ["container", "image"])
def test_wrong_release(tmp_path, monkeypatch, change):
    (tmp_path / "baseline.json").write_text(json.dumps(sample()))
    monkeypatch.setattr(r.soak, "request", Mock())
    monkeypatch.setattr(
        r.soak,
        "inspect",
        Mock(side_effect=["stable", "new" if change == "container" else "stable"]),
    )
    result = sample()
    if change == "image":
        result["image"] = "wrong"
    monkeypatch.setattr(r.performance, "run", Mock(return_value=(None, result)))
    assert r.verify(tmp_path, "green") == "unverified"


def test_high_baseline_can_mask_candidate_slowdown():
    stage = sample(289, 62, original_p95_ms=174)
    assert diagnose(sample(363), stage, []) == "slower_than_control"
    assert (
        diagnose(sample(363), sample(175, 62, original_p95_ms=174), [])
        == "within_limits"
    )
