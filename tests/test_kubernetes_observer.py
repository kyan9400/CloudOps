import io
from unittest.mock import patch

from deploy.kubernetes.observability import exporter


def hpa():
    return {"spec": {"metrics": [{"resource": {"target": {"averageUtilization": 60}}}]}}


def test_unsampled_cpu_and_scale_time_are_absent():
    values = exporter.measurements({"spec": {"replicas": 2}}, hpa())
    assert values == {
        "ready_replicas": 0,
        "desired_replicas": 2,
        "cpu_target_percent": 60,
    }


def test_scale_up_distinguishes_requested_from_ready():
    controller = hpa()
    controller["status"] = {
        "lastScaleTime": "2026-01-01T00:00:00Z",
        "currentMetrics": [
            {"resource": {"name": "cpu", "current": {"averageUtilization": 142}}}
        ],
    }
    deployment = {"spec": {"replicas": 3}, "status": {"readyReplicas": 2}}
    values = exporter.measurements(deployment, controller)
    assert values["cpu_percent"] == 142
    assert values["desired_replicas"] == 3
    assert values["ready_replicas"] == 2
    assert values["last_scale_timestamp_seconds"] == 1767225600


def response(payload):
    body = io.BytesIO(payload)
    body.status = 200
    return body


def test_cluster_read_failure_still_probes_service():
    with (
        patch.object(exporter, "read_object", side_effect=TimeoutError),
        patch.object(exporter, "urlopen", return_value=response(b'{"status":"ok"}')),
    ):
        result = exporter.scrape()
    assert b"cloudops_k8s_objects_up 0\n" in result
    assert b"cloudops_k8s_probe_success 1\n" in result
    assert b"ready_replicas" not in result


def test_bad_health_body_does_not_hide_cluster_metrics():
    with (
        patch.object(
            exporter, "read_object", side_effect=[{"spec": {"replicas": 2}}, hpa()]
        ),
        patch.object(
            exporter, "urlopen", return_value=response(b'{"status":"broken"}')
        ),
    ):
        result = exporter.scrape()
    assert b"cloudops_k8s_objects_up 1\n" in result
    assert b"cloudops_k8s_probe_success 0\n" in result
    assert b"cloudops_k8s_probe_duration_seconds " in result
