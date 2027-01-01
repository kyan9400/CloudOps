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
        assert evidence == tmp_path / f"stage-{share}.json"
        evidence.write_text("{}")

    gate.performance.check.side_effect = check
    gate.main(f"stage-{share}", tmp_path, "green", "cloudops-bg")
    expected = "green" if share == 100 else None
    assert gate.soak.request.call_args_list == [call(expected), call(expected)]
    assert (tmp_path / "candidate.json").exists() == (share == 100)
