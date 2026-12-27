from unittest.mock import patch

import pytest

from scripts import k8s_failure_drill as drill


def test_preflight_accepts_receiver_metadata():
    with (
        patch.object(drill, "k", side_effect=["node/cloudops-control-plane", ""]),
        patch.object(drill, "service_check"),
        patch.object(drill, "state", return_value=("inactive", 0)),
        patch.object(
            drill, "manager", side_effect=['[{"name":"telegram","labels":{}}]', "[]"]
        ),
        patch.object(drill, "counters", return_value=(4, 0)),
    ):
        assert drill.preflight() == (4, 0)


def test_refuse_overlapping_drill():
    with (
        patch.object(
            drill, "k", side_effect=["node/cloudops-control-plane", "job/existing"]
        ),
        patch.object(drill, "service_check"),
        pytest.raises(RuntimeError, match="already exists"),
    ):
        drill.preflight()


def test_never_delete_a_replacement():
    with (
        patch.object(drill, "k", return_value="other-uid") as k,
        pytest.raises(RuntimeError, match="identity changed"),
    ):
        drill.cleanup("original-uid")
    assert k.call_count == 1


def test_interrupted_wait_cleans_up_only_owned_job():
    with (
        patch.object(drill, "preflight", return_value=(4, 0)),
        patch.object(
            drill, "k", side_effect=['{"metadata":{"uid":"owned"}}', KeyboardInterrupt]
        ),
        patch.object(drill, "cleanup") as cleanup,
        pytest.raises(KeyboardInterrupt),
    ):
        drill.drill()
    cleanup.assert_called_once_with("owned")


@pytest.mark.parametrize("totals", [(5, 1), (0, 0), (6, 0)])
def test_failed_reset_or_ambiguous_request_is_not_success(totals):
    with (
        patch.object(drill, "state", return_value=("firing", 1)),
        patch.object(
            drill,
            "manager",
            return_value='[{"labels":{"alertname":"CloudOpsKubernetesPodFailure"}}]',
        ),
        patch.object(drill, "counters", return_value=totals),
        pytest.raises(RuntimeError, match="counters"),
    ):
        drill.wait_for("firing", (4, 0))


def test_unrelated_alert_cannot_confirm_delivery():
    with (
        patch.object(drill, "state", return_value=("firing", 1)),
        patch.object(
            drill, "manager", return_value='[{"labels":{"alertname":"Other"}}]'
        ),
        pytest.raises(RuntimeError, match="Concurrent"),
    ):
        drill.wait_for("firing", (4, 0))
