import json

import pytest

from scripts import performance as perf


def sample(**changes):
    return dict(BASE, **changes)


BASE = {
    "workload": "nginx-health-v1",
    "rate": 15,
    "duration": 60,
    "run": "reference",
    "image": "green-image",
    "p95_ms": 20,
    "rps": 15,
}


@pytest.mark.parametrize("p95,expected", [(24.99, False), (25, True), (28, True)])
def test_latency_threshold(p95, expected):
    assert bool(perf.compare(BASE, sample(p95_ms=p95))) == expected


def test_both_latency_conditions_required():
    assert not perf.compare(sample(p95_ms=2), sample(p95_ms=6))
    assert not perf.compare(sample(p95_ms=100), sample(p95_ms=110))


def test_throughput_and_combined_failures():
    assert not perf.compare(BASE, sample(rps=13.5))
    assert len(perf.compare(BASE, sample(rps=13.49, p95_ms=30))) == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"duration": 30},
        {"rate": 20},
        {"workload": "other"},
        {"rps": 0},
        {"p95_ms": float("nan")},
    ],
)
def test_invalid_comparison(fields):
    with pytest.raises(ValueError):
        perf.compare(BASE, sample(**fields))


def test_regression_writes_report_and_preserves_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(perf, "ROOT", tmp_path)
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(BASE))
    monkeypatch.setattr(perf, "run", lambda: (tmp_path, sample(run="trial", p95_ms=40)))
    with pytest.raises(SystemExit):
        perf.check(path)
    assert "FAIL" in (tmp_path / "comparison.md").read_text()
    assert json.loads(path.read_text()) == BASE


def test_preserve_existing_baseline(tmp_path, monkeypatch):
    path = tmp_path / "baseline.json"
    path.write_text("original")
    monkeypatch.setattr(perf, "run", lambda: pytest.fail("unexpected load"))
    with pytest.raises(SystemExit, match="already exists"):
        perf.baseline(path)
    assert path.read_text() == "original"


def test_failed_soak_is_never_a_baseline(tmp_path, monkeypatch):
    def fail():
        raise RuntimeError("unhealthy")

    path = tmp_path / "baseline.json"
    monkeypatch.setattr(perf, "run", fail)
    with pytest.raises(RuntimeError, match="unhealthy"):
        perf.baseline(path)
    assert not path.exists()


@pytest.mark.parametrize(
    "code,outcome,p95,passed",
    [
        (1, "rolled_back", 140, True),
        (1, "rolled_back", 21, False),
        (1, "unchanged", 140, False),
        (0, "rolled_back", 140, False),
    ],
)
def test_drill_requires_latency_and_rollback(tmp_path, code, outcome, p95, passed):
    from scripts.performance_drill import verify

    (tmp_path / "result").write_text(outcome)
    (tmp_path / "baseline.json").write_text(json.dumps(BASE))
    (tmp_path / "candidate.json").write_text(json.dumps(sample(p95_ms=p95)))
    if passed:
        assert verify(tmp_path, code) == BASE
    else:
        with pytest.raises(RuntimeError):
            verify(tmp_path, code)
