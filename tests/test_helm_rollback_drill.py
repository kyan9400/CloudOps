from pathlib import Path

import pytest

from scripts import helm_rollback_drill as drill


def test_failure_is_isolated_to_temporary_chart(tmp_path):
    original = drill.CHART / "templates/deployment.yaml"
    before = original.read_text()
    chart = drill.broken_copy(tmp_path)
    broken = (chart / "templates/deployment.yaml").read_text()
    assert original.read_text() == before
    assert broken == before.replace(drill.READY, drill.BAD)
    assert broken.count(drill.BAD) == 1
    assert chart.resolve().is_relative_to(Path(tmp_path).resolve())


def test_reject_unrelated_changes():
    with pytest.raises(RuntimeError, match="manifest"):
        drill.verify_candidate(
            "replicas: 2\n" + drill.READY, "replicas: 1\n" + drill.BAD
        )


def test_manifest_tolerates_only_trailing_blank_lines():
    drill.verify_candidate(drill.READY + "\n\n", drill.BAD + "\n")
    with pytest.raises(RuntimeError):
        drill.verify_candidate("other", "other")


def test_rollback_requires_failed_upgrade_and_new_revision():
    failed = {"revision": 8, "status": "failed"}
    restored = {"revision": 9, "status": "deployed", "rollback_revision": 7}
    drill.verify_history(7, [failed, restored])
    for change in ({"rollback_revision": 6}, {"status": "failed"}, {"revision": 10}):
        with pytest.raises(RuntimeError):
            drill.verify_history(7, [failed, restored | change])
    with pytest.raises(RuntimeError):
        drill.verify_history(7, [failed | {"status": "deployed"}, restored])


def test_old_or_unrelated_events_are_not_evidence():
    def event(uid, name, message):
        return {
            "metadata": {"uid": uid},
            "involvedObject": {"name": name},
            "message": message,
        }

    message = "Readiness probe failed: HTTP probe failed with statuscode: 404"
    events = [
        event("old", "lab-api-a", message),
        event("new", "other", message),
        event("error", "lab-api-b", "Failed to pull image"),
    ]
    assert not drill.readiness_failures(events) - {"old"}
    assert drill.readiness_failures([event("new", "lab-api-b", message)]) == {"new"}


def test_availability_requires_samples_and_no_failures():
    drill.verify_samples([True, True])
    with pytest.raises(RuntimeError, match="1 of 3"):
        drill.verify_samples([True, False, True])
    with pytest.raises(RuntimeError, match="No health samples"):
        drill.verify_samples([])
