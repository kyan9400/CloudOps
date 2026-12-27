"""Read CloudOps workload state and time one internal health request per scrape."""

import json
import ssl
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def read_object(resource):
    return fetch(f"/apis/{resource}/cloudops-api")


def read_pods():
    return fetch("/api/v1/namespaces/cloudops/pods?labelSelector=app%3Dcloudops-api")[
        "items"
    ]


def pod_failed(pod):
    if pod.get("metadata", {}).get("deletionTimestamp"):
        return False
    status = pod.get("status", {})
    if status.get("phase") == "Failed":
        return True
    for key in ("initContainerStatuses", "containerStatuses"):
        for container in status.get(key, []):
            state = container.get("state", {})
            if state.get("terminated", {}).get("exitCode", 0) != 0:
                return True
            if state.get("waiting", {}).get("reason") in {
                "CrashLoopBackOff",
                "ErrImagePull",
                "ImagePullBackOff",
                "CreateContainerConfigError",
                "CreateContainerError",
                "RunContainerError",
                "InvalidImageName",
            }:
                return True
    return False


def fetch(path):
    url = f"https://kubernetes.default.svc{path}"
    token = (ACCOUNT / "token").read_text().strip()
    request = Request(url, headers={"Authorization": f"Bearer {token}"})
    with urlopen(
        request,
        context=ssl.create_default_context(cafile=str(ACCOUNT / "ca.crt")),
        timeout=2,
    ) as response:
        return json.load(response)


def measurements(deploy, hpa):
    status = hpa.get("status", {})
    data = {
        "ready_replicas": deploy.get("status", {}).get("readyReplicas", 0),
        "desired_replicas": deploy["spec"]["replicas"],
        "cpu_target_percent": hpa["spec"]["metrics"][0]["resource"]["target"][
            "averageUtilization"
        ],
    }
    for metric in status.get("currentMetrics", []):
        resource = metric.get("resource", {})
        current = resource.get("current", {})
        if resource.get("name") == "cpu" and "averageUtilization" in current:
            data["cpu_percent"] = current["averageUtilization"]
    if status.get("lastScaleTime"):
        data["last_scale_timestamp_seconds"] = datetime.fromisoformat(
            status["lastScaleTime"]
        ).timestamp()
    return data


def scrape():
    data = {}
    try:
        deploy = read_object("apps/v1/namespaces/cloudops/deployments")
        hpa = read_object("autoscaling/v2/namespaces/cloudops/horizontalpodautoscalers")
        data.update(measurements(deploy, hpa))
        data["failed_pods"] = sum(pod_failed(pod) for pod in read_pods())
        data["objects_up"] = 1
    except (OSError, ValueError, KeyError, IndexError):
        data["objects_up"] = 0

    start = time.monotonic()
    try:
        with urlopen("http://cloudops-api/health", timeout=2) as response:
            data["probe_success"] = int(
                response.status == 200 and json.load(response) == {"status": "ok"}
            )
    except (OSError, ValueError):
        data["probe_success"] = 0
    data["probe_duration_seconds"] = time.monotonic() - start
    return "".join(
        f"cloudops_k8s_{key} {value}\n" for key, value in data.items()
    ).encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/metrics":
            self.send_error(404)
            return
        body = scrape()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9103), Handler).serve_forever()
