from copy import deepcopy
from unittest.mock import Mock

import pytest

from scripts import gitops_drift_drill as d


def status(start="2026-12-27T18:31:07Z"):
    return {
        "health": {"status": "Healthy"},
        "sync": {"status": "Synced", "revision": "abc"},
        "operationState": {
            "phase": "Succeeded",
            "startedAt": start,
            "operation": {"initiatedBy": {"automated": True}},
            "syncResult": {
                "revision": "abc",
                "resources": [
                    {
                        "kind": "Service",
                        "name": d.SERVICE,
                        "namespace": d.APP,
                        "status": "Synced",
                    }
                ],
            },
        },
    }


def test_requires_new_automatic_service_sync():
    before = status()
    assert not d.repaired(before, before)
    after = status("2026-12-27T18:32:07Z")
    assert d.repaired(before, after)
    op = after["operationState"]
    op["operation"]["initiatedBy"] = {"username": "admin"}
    assert not d.repaired(before, after)
    op["operation"]["initiatedBy"] = {"automated": True}
    op["syncResult"]["resources"][0]["kind"] = "Deployment"
    assert not d.repaired(before, after)
    after["sync"]["revision"] = "def"
    with pytest.raises(RuntimeError, match="revision"):
        d.repaired(before, after)


@pytest.fixture
def lab(monkeypatch):
    obj = {
        "metadata": {"uid": "original", "labels": {d.KEY: d.EXPECTED}},
        "spec": {"selector": {"app.kubernetes.io/instance": d.APP}},
    }

    def patch(uid, old, new):
        assert obj["metadata"]["uid"] == uid and d.label(obj) == old
        obj["metadata"]["labels"][d.KEY] = new
        return deepcopy(obj)

    monkeypatch.setattr(d, "health", Mock())
    monkeypatch.setattr(d, "change", Mock(side_effect=patch))
    monkeypatch.setattr(d, "service", lambda: obj)
    return obj


def test_reject_routing_change(lab):
    lab["spec"]["selector"][d.KEY] = d.EXPECTED
    with pytest.raises(RuntimeError, match="selector"):
        d.drill(status(), lab)
    d.change.assert_not_called()


@pytest.mark.parametrize("concurrent", ["none", "replacement", "label"])
def test_failed_drill_only_cleans_own_marker(lab, monkeypatch, concurrent):
    def observe():
        if concurrent == "replacement":
            lab["metadata"]["uid"] = "replacement"
        if concurrent == "label":
            lab["metadata"]["labels"][d.KEY] = "other"
        return lab

    monkeypatch.setattr(d, "service", observe)
    with pytest.raises(TimeoutError):
        d.drill(status(), deepcopy(lab), timeout=0)
    if concurrent == "none":
        assert d.label(lab) == d.EXPECTED and d.change.call_count == 2
    else:
        assert d.change.call_count == 1


def test_auto_repair_needs_no_cleanup(lab, monkeypatch):
    original = deepcopy(lab)
    monkeypatch.setattr(d, "service", lambda: original)
    monkeypatch.setattr(d, "application", lambda: status("2026-12-27T18:32:07Z"))
    d.drill(status(), original)
    assert d.health.call_count == 2 and d.change.call_count == 1
