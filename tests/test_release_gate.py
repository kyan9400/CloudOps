from unittest.mock import Mock, call

import pytest

from scripts import release_gate as gate


@pytest.fixture
def lab(monkeypatch):
    for name in ["request", "inspect"]:
        monkeypatch.setattr(gate.soak, name, Mock())
    for name in ["baseline", "check"]:
        monkeypatch.setattr(gate.performance, name, Mock())
    monkeypatch.setenv("SOAK_SECONDS", "3600")
    monkeypatch.setenv("SOAK_RPS", "40")


@pytest.mark.parametrize("phase,slot", [("baseline", "green"), ("check", "blue")])
def test_agent_enforces_same_local_workload(lab, tmp_path, phase, slot):
    gate.main(phase, tmp_path, slot, "cloudops-bg")
    assert gate.soak.settings() == (15, 30)
    assert gate.soak.request.call_args_list == [call(slot), call(slot)]
    assert gate.soak.inspect.call_args_list == [call(slot), call(slot)]
    if phase == "baseline":
        gate.performance.baseline.assert_called_once_with(tmp_path / "baseline.json")
        gate.performance.check.assert_not_called()
    else:
        gate.performance.check.assert_called_once_with(
            tmp_path / "baseline.json", evidence=tmp_path / "candidate.json"
        )


def test_rejects_container_replacement(lab, tmp_path):
    gate.soak.inspect.side_effect = ["before", "after"]
    with pytest.raises(RuntimeError, match="changed"):
        gate.main("check", tmp_path, "blue", "cloudops-bg")


def test_rejects_wrong_slot_before_load(lab, tmp_path):
    gate.soak.request.side_effect = RuntimeError("wrong slot")
    with pytest.raises(RuntimeError, match="wrong slot"):
        gate.main("baseline", tmp_path, "green", "cloudops-bg")
    gate.performance.baseline.assert_not_called()


@pytest.mark.parametrize("phase", ["baseline", "check"])
def test_missing_metrics_never_pass(lab, tmp_path, phase):
    getattr(gate.performance, phase).side_effect = RuntimeError("missing metrics")
    with pytest.raises(RuntimeError, match="missing metrics"):
        gate.main(phase, tmp_path, "green", "cloudops-bg")


def test_slow_release_propagates_nonzero_exit(lab, tmp_path):
    gate.performance.check.side_effect = SystemExit("Performance regression detected")
    with pytest.raises(SystemExit, match="regression"):
        gate.main("check", tmp_path, "blue", "cloudops-bg")


@pytest.mark.parametrize("share", [10, 25, 50, 100])
def test_canary_stage_evidence(lab, tmp_path, share):
    def check(path, *, evidence, stage):
        assert path == tmp_path / "baseline.json"
        assert (stage.target, stage.percent) == ("green", share)
        assert evidence == tmp_path / "attempts" / f"stage-{share}-1.json"
        evidence.write_text("{}")

    gate.performance.check.side_effect = check
    gate.main(f"stage-{share}", tmp_path, "green", "cloudops-bg")
    expected = "green" if share == 100 else None
    assert gate.soak.request.call_args_list == [call(expected), call(expected)]
    assert (tmp_path / "candidate.json").exists() == (share == 100)


@pytest.mark.parametrize(
    "results,accepted,waits",
    [
        ("P", True, []),
        ("FPP", True, [5, 10]),
        ("FF", False, [5]),
        ("FPF", False, [5, 10]),
    ],
)
def test_retry_decision(lab, monkeypatch, tmp_path, results, accepted, waits):
    sleep = Mock()
    monkeypatch.setattr(gate.time, "sleep", sleep)
    stages = []

    def sample(path, *, evidence, stage):
        assert path == tmp_path / "baseline.json"
        assert (stage.target, stage.percent) == ("blue", 100)
        assert not stage.candidate
        stage.add("blue", 10)
        stages.append(stage)
        index = len(stages)
        evidence.write_text(str(index))
        if results[index - 1] == "F":
            raise gate.performance.Regression("latency")

    gate.performance.check.side_effect = sample
    if accepted:
        gate.main("stage-100", tmp_path, "blue", "cloudops-bg")
        assert (tmp_path / "candidate.json").read_text() == str(len(results))
    else:
        with pytest.raises(gate.performance.Regression):
            gate.main("stage-100", tmp_path, "blue", "cloudops-bg")
        assert not (tmp_path / "candidate.json").exists()
    assert len(stages) == len(results)
    assert sleep.call_args_list == [call(t) for t in waits]
    for n in range(1, len(results) + 1):
        assert (tmp_path / "attempts" / f"stage-100-{n}.json").read_text() == str(n)


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError("metrics unavailable"),
        ValueError("wrong split"),
        TimeoutError(),
        SystemExit("missing baseline"),
    ],
)
def test_no_retry_on_invalid_run(lab, tmp_path, error):
    gate.performance.check.side_effect = error
    with pytest.raises(type(error)):
        gate.main("stage-10", tmp_path, "green", "cloudops-bg")
    gate.performance.check.assert_called_once()


def test_replaced_candidate_aborts_before_retry(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(gate.time, "sleep", Mock())
    gate.soak.inspect.side_effect = ["original", "replacement"]

    def reject(path, *, evidence, stage):
        evidence.write_text("{}")
        raise gate.performance.Regression("slow")

    gate.performance.check.side_effect = reject
    with pytest.raises(RuntimeError, match="changed between"):
        gate.main("stage-25", tmp_path, "green", "cloudops-bg")
    gate.performance.check.assert_called_once()
    assert not (tmp_path / "attempts/stage-25-2.json").exists()
