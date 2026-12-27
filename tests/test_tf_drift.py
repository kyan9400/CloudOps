import json
from unittest.mock import Mock, call

import pytest

from scripts import tf_drift as drift


@pytest.fixture
def alerts(tmp_path, monkeypatch):
    monkeypatch.setattr(drift, "STATE", tmp_path / "status")
    send = Mock(return_value=True)
    monkeypatch.setattr(drift.deployment_history, "notify", send)
    return send


def test_transitions(alerts, monkeypatch):
    monkeypatch.setattr(drift, "plan", Mock(side_effect=[0, 2, 2, 1, 1, 0, 0]))
    assert [drift.monitor() for _ in range(7)] == [0, 0, 0, 1, 1, 0, 0]
    assert [
        c.args[0].splitlines()[1].split(" ·")[0] for c in alerts.call_args_list
    ] == ["DRIFT", "CHECK FAILED", "RECOVERED"]


def test_retry_unacknowledged(alerts):
    alerts.side_effect = [False, True]
    assert not drift.report(2)
    assert not drift.STATE.exists()
    assert drift.report(2)
    assert drift.report(2)
    assert alerts.call_count == 2


def test_missing_terraform(alerts, monkeypatch):
    monkeypatch.setattr(drift, "plan", Mock(side_effect=FileNotFoundError))
    assert drift.monitor() == 1
    assert "CHECK FAILED" in alerts.call_args.args[0]


def change():
    return {
        "address": "docker_container.api",
        "change": {
            "actions": ["update"],
            "before": {"id": "a", "memory": 384},
            "after": {"id": "a", "memory": 256},
        },
    }


def test_only_memory():
    drift.verify_change({"resource_changes": [change()]}, "a")


@pytest.mark.parametrize("case", ["replace", "other", "wrong_id", "extra", "network"])
def test_reject_unsafe_plan(case):
    item = change()
    changes = [item]
    if case == "replace":
        item["change"]["actions"] = ["delete", "create"]
    if case == "other":
        item["change"]["after"]["cpus"] = "2"
    if case == "wrong_id":
        item["change"]["before"]["id"] = "other"
    if case == "extra":
        changes.append(change())
    if case == "network":
        item["address"] = "docker_network.staging"
    with pytest.raises(RuntimeError):
        drift.verify_change({"resource_changes": changes}, "a")


def test_drill_preserves_existing_drift(monkeypatch):
    monkeypatch.setattr(drift, "plan", Mock(return_value=2))
    update = Mock()
    monkeypatch.setattr(drift, "memory", update)
    with pytest.raises(RuntimeError):
        drift.drill()
    update.assert_not_called()


def test_restore_on_failed_plan(alerts, monkeypatch):
    monkeypatch.setattr(drift, "plan", Mock(side_effect=[0, 1]))
    monkeypatch.setattr(
        drift,
        "inspect",
        Mock(
            side_effect=[
                ("a", "start", 256 * 1024**2, "healthy"),
                ("a", "start", 384 * 1024**2, "healthy"),
            ]
        ),
    )
    state = {
        "values": {
            "root_module": {
                "resources": [
                    {"address": "docker_container.api", "values": {"id": "a"}}
                ]
            }
        }
    }
    monkeypatch.setattr(
        drift.subprocess, "check_output", Mock(return_value=json.dumps(state))
    )
    update = Mock()
    monkeypatch.setattr(drift, "memory", update)
    with pytest.raises(RuntimeError):
        drift.drill()
    assert update.call_args_list == [call("a", 384), call("a", 256)]
    alerts.assert_not_called()
