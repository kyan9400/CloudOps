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
            exporter, "read_pods", return_value=[{"status": {"phase": "Failed"}}]
        ),
        patch.object(
            exporter, "read_object", side_effect=[{"spec": {"replicas": 2}}, hpa()]
        ),
        patch.object(
            exporter, "urlopen", return_value=response(b'{"status":"broken"}')
        ),
    ):
        result = exporter.scrape()
    assert b"cloudops_k8s_failed_pods 1\n" in result
    assert b"cloudops_k8s_objects_up 1\n" in result
    assert b"cloudops_k8s_probe_success 0\n" in result
    assert b"cloudops_k8s_probe_duration_seconds " in result


def test_pod_failure_states_and_normal_rollout():
    def pod(reason, init=False):
        key = "initContainerStatuses" if init else "containerStatuses"
        return {"status": {key: [{"state": {"waiting": {"reason": reason}}}]}}

    deleting = pod("CrashLoopBackOff")
    deleting["metadata"] = {"deletionTimestamp": "2026-01-01T00:00:00Z"}
    items = [
        pod("CrashLoopBackOff"),
        pod("ImagePullBackOff"),
        pod("ErrImagePull", init=True),
        {"status": {"phase": "Failed"}},
        {"status": {"containerStatuses": [{"state": {"terminated": {"exitCode": 1}}}]}},
        pod("ContainerCreating"),
        pod("PodInitializing"),
        deleting,
        {"status": {"phase": "Running"}},
    ]
    assert [exporter.pod_failed(p) for p in items] == [True] * 5 + [False] * 4


def test_pod_list_failure_is_not_zero_failures():
    with (
        patch.object(
            exporter, "read_object", side_effect=[{"spec": {"replicas": 2}}, hpa()]
        ),
        patch.object(exporter, "read_pods", side_effect=TimeoutError),
        patch.object(exporter, "urlopen", return_value=response(b'{"status":"ok"}')),
    ):
        result = exporter.scrape()
    assert b"cloudops_k8s_objects_up 0\n" in result
    assert b"cloudops_k8s_failed_pods" not in result
    assert b"cloudops_k8s_desired_replicas 2\n" in result
