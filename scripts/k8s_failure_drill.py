"""One bounded failure drill for the local Kind and Telegram lab."""

import json
import signal
import subprocess
import time
from pathlib import Path
from urllib.request import urlopen

JOB = "cloudops-failure-drill"
ALERT = "CloudOpsKubernetesPodFailure"
MANIFEST = "infra/kind/failure-drill.yaml"
HOME = Path.home()


def run(*args):
    return subprocess.check_output(args, text=True, timeout=100).strip()


def k(*args):
    return run(
        HOME / ".local/bin/kubectl-1.37",
        "--kubeconfig",
        HOME / ".kube/cloudops-kind.yaml",
        "--context=kind-cloudops",
        "-n",
        "cloudops",
        "--request-timeout=90s",
        *args,
    )


def docker(*args):
    return run("docker", "--host=unix:///run/cloudops-docker.sock", "exec", *args)


def manager(path):
    return docker(
        "cloudops-alertmanager-1", "wget", "-qO-", "http://127.0.0.1:9093/" + path
    )


def prometheus(path):
    with urlopen("http://127.0.0.1:9090/api/v1/" + path, timeout=8) as response:
        return json.load(response)["data"]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def counters():
    stats = manager("metrics").splitlines()

    def value(key):
        prefix = (
            "alertmanager_notification_requests"
            + key
            + '_total{integration="telegram"} '
        )
        return int(
            float(next(line.split()[1] for line in stats if line.startswith(prefix)))
        )

    return value(""), value("_failed")


def state():
    rules = [
        r
        for g in prometheus("rules")["groups"]
        for r in g["rules"]
        if r["type"] == "alerting"
    ]
    require(
        all(r["state"] == "inactive" for r in rules if r["name"] != ALERT),
        "Another alert is active",
    )
    matches = [r for r in rules if r["name"] == ALERT and r["health"] == "ok"]
    require(len(matches) == 1, "Expected one healthy pod failure rule")
    rows = prometheus("query?query=cloudops_k8s_failed_pods%5B45s%5D")["result"]
    require(
        len(rows) == 1
        and rows[0]["metric"]["job"] == "cloudops-kind"
        and rows[0]["values"],
        "Missing or stale observer data",
    )
    return matches[0]["state"], int(rows[0]["values"][-1][1])


def service_check():
    deployment = json.loads(k("get", "deploy/cloudops-api", "-o", "json"))
    desired = deployment["spec"]["replicas"]
    require(
        desired >= 2 and deployment["status"].get("readyReplicas") == desired,
        "API replicas are not ready",
    )
    svc = json.loads(k("get", "svc/cloudops-api", "-o", "json"))["spec"]
    require(
        not svc.get("publishNotReadyAddresses"), "Service could route to an unready pod"
    )
    body = docker(
        "cloudops-control-plane",
        "curl",
        "-fsS",
        "--max-time",
        "6",
        f"http://{svc['clusterIP']}/health",
    )
    require(json.loads(body) == {"status": "ok"}, "API health check failed")
    print(f"API healthy with {desired} ready replicas")


def preflight():
    require(
        k("get", "nodes", "-o", "name") == "node/cloudops-control-plane",
        "Expected the local Kind node",
    )
    service_check()
    require(
        not k("get", "job/" + JOB, "--ignore-not-found", "-o", "name"),
        "Drill Job already exists",
    )
    require(state() == ("inactive", 0), "Observer already reports a failure")
    require(
        [r["name"] for r in json.loads(manager("api/v2/receivers"))] == ["telegram"],
        "Expected the Telegram receiver",
    )
    require(not json.loads(manager("api/v2/alerts")), "Alertmanager already has alerts")
    return counters()


def wait_for(target, baseline, timeout=150):
    requests, failures = baseline
    deadline = time.monotonic() + timeout
    previous = None
    while time.monotonic() < deadline:
        current, count = state()
        alerts = json.loads(manager("api/v2/alerts"))
        require(
            all(a["labels"]["alertname"] == ALERT for a in alerts),
            "Concurrent alert detected",
        )
        sent, errors = counters()
        require(
            errors == failures and requests <= sent <= requests + 1,
            "Telegram counters changed unexpectedly",
        )
        if (current, count, sent) != previous:
            print(
                f"Failed pods {count}, alert {current}, Telegram requests {sent}, errors {errors}"
            )
            previous = (current, count, sent)
        firing = target == "firing"
        if (
            current == target
            and count == int(firing)
            and bool(alerts) == firing
            and sent == requests + 1
        ):
            return sent, errors
        time.sleep(4)
    raise RuntimeError(f"Timed out waiting for {target} and its Telegram request")


def cleanup(uid):
    current = k(
        "get", "job/" + JOB, "--ignore-not-found", "-o", "jsonpath={.metadata.uid}"
    )
    if current:
        require(current == uid, "Job identity changed, refusing deletion")
        print(k("delete", "job/" + JOB, "--cascade=foreground", "--timeout=20s"))


def drill():
    baseline = preflight()
    print(
        "Creating an isolated failing Job. Expect real Telegram firing and recovery messages."
    )
    uid = json.loads(k("create", "-f", MANIFEST, "-o", "json"))["metadata"]["uid"]
    try:
        k("wait", "--for=condition=failed", "job/" + JOB, "--timeout=80s")
        pods = json.loads(
            k(
                "get",
                "pods",
                "-l",
                "batch.kubernetes.io/controller-uid=" + uid,
                "-o",
                "json",
            )
        )["items"]
        require(len(pods) == 1, "Expected a single drill pod")
        status = pods[0]["status"]
        require(
            status["phase"] == "Failed"
            and status["containerStatuses"][0]["state"]["terminated"]["exitCode"] == 1,
            "Unexpected pod failure",
        )
        require(
            "CloudOps lab drill: intentional failure" in k("logs", "job/" + JOB),
            "Missing expected drill log",
        )
        print("Intentional exit 1 confirmed")
        fired = wait_for("firing", baseline)
        service_check()
    finally:
        cleanup(uid)
    wait_for("inactive", fired)
    service_check()
    print("Drill passed. Alertmanager recorded both Telegram requests without errors.")


if __name__ == "__main__":

    def interrupt(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    drill()
