import pytest

from scripts.canary import Stage
from scripts.performance import compare


def samples(percent, count, latency=4.0, target="blue"):
    stage = Stage(target, percent)
    for _ in range(count):
        stage.add(target, latency)
    for _ in range(450 - count):
        stage.add("green" if target == "blue" else "blue", 3.0)
    return stage


@pytest.mark.parametrize("target", ["blue", "green"])
@pytest.mark.parametrize("percent,count", [(10, 45), (25, 110), (50, 228), (100, 450)])
def test_promotion(target, percent, count):
    stage = samples(percent, count, target=target)
    stage.validate()
    assert stage.metrics()["candidate_count"] == count
    assert stage.metrics()["candidate_p95_ms"] == 4.0


@pytest.mark.parametrize(
    "percent,count", [(10, 0), (10, 19), (10, 160), (25, 215), (50, 45), (100, 449)]
)
def test_bad_split(percent, count):
    with pytest.raises(ValueError):
        samples(percent, count).validate()


def test_candidate_tail_is_not_diluted():
    stage = samples(10, 45)
    stage.candidate[-4:] = [130.0] * 4
    ref = {
        "workload": "nginx-health-v1",
        "image": "original",
        "rate": 15,
        "duration": 30,
        "run": "one",
        "rps": 15.0,
        "p95_ms": 4,
    }
    assert compare(ref, {**ref, "p95_ms": stage.metrics()["candidate_p95_ms"]})


def test_reject_invalid_route():
    with pytest.raises(ValueError):
        Stage("red", 10)
    with pytest.raises(ValueError):
        Stage("blue", 90)


def test_report_separates_slots(tmp_path):
    import json

    from scripts import soak

    stage = samples(10, 45, 120)
    soak.report(
        tmp_path,
        1,
        "blue",
        "demo",
        15,
        30,
        [],
        stage.candidate + stage.original,
        {"errors": 0, "skipped": 0},
        "PASS",
        stage,
    )
    assert json.loads((tmp_path / "candidate-ms.json").read_text()) == stage.candidate
    assert json.loads((tmp_path / "original-ms.json").read_text()) == stage.original
    assert "Original 405 requests" in (tmp_path / "report.md").read_text()
