"""Prove Argo CD self-healing on one Service in the local Kind lab."""

import ipaddress
import json
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

APP = "cloudops-gitops"
SERVICE = "cloudops-gitops-api"
KEY = "app.kubernetes.io/name"
EXPECTED = "cloudops-api"
NODE = "cloudops-control-plane"
KUBE = [
    Path.home() / ".local/bin/kubectl-1.37",
    "--kubeconfig",
    Path.home() / ".kube/cloudops-kind.yaml",
    "--context",
    "kind-cloudops",
    "--request-timeout=30s",
]


def run(*args):
    return subprocess.check_output(args, text=True, timeout=40).strip()


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def kube(namespace, *args):
    return json.loads(run(*KUBE, "-n", namespace, *args, "-o", "json"))


def service():
    return kube(APP, "get", "service", SERVICE)


def label(obj):
    return obj["metadata"]["labels"].get(KEY)


def change(uid, old, new):
    # Test and write together to avoid clobbering another user's change.
    path = "/metadata/labels/app.kubernetes.io~1name"
    patch = [
        {"op": "test", "path": "/metadata/uid", "value": uid},
        {"op": "test", "path": path, "value": old},
        {"op": "replace", "path": path, "value": new},
    ]
    return kube(
        APP, "patch", "service", SERVICE, "--type=json", "-p", json.dumps(patch)
    )


def application():
    app = kube("argocd", "get", "application.argoproj.io", APP)
    spec = app["spec"]
    auto = spec["syncPolicy"]["automated"]
    src = spec["source"]
    require(
        spec["project"] == "cloudops"
        and spec["destination"]["namespace"] == APP
        and spec["destination"]["server"] == "https://kubernetes.default.svc"
        and src["repoURL"] == "https://github.com/kyan9400/CloudOps.git"
        and src["targetRevision"] == "main"
        and src["path"] == "deploy/helm/cloudops-api"
        and auto.get("enabled") is not False
        and auto.get("selfHeal") is True
        and not auto.get("prune"),
        "Expected the CloudOps lab with self-healing on and pruning off",
    )
    return app["status"]


def ready(status):
    return (
        status["sync"]["status"] == "Synced"
        and status["health"]["status"] == "Healthy"
        and status["operationState"]["phase"] == "Succeeded"
    )


def repaired(before, after):
    revision = before["sync"]["revision"]
    require(after["sync"]["revision"] == revision, "Git revision changed during drill")
    op = after["operationState"]
    result = op.get("syncResult", {})
    return (
        ready(after)
        and op.get("startedAt") > before["operationState"]["startedAt"]
        and op["operation"].get("initiatedBy", {}).get("automated") is True
        and result.get("revision") == revision
        and any(
            r.get("kind") == "Service"
            and r.get("name") == SERVICE
            and r.get("namespace") == APP
            and r.get("status") == "Synced"
            for r in result.get("resources", [])
        )
    )


def health(spec):
    ip = ipaddress.IPv4Address(spec["clusterIP"])
    require(
        ip.is_private and spec["ports"][0]["port"] == 80, "Unexpected Service address"
    )
    body = run(
        "docker",
        "--host=unix:///run/cloudops-docker.sock",
        "exec",
        NODE,
        "curl",
        "--max-time",
        "8",
        "-fsS",
        f"http://{ip}/health",
    )
    require(json.loads(body) == {"status": "ok"}, "API health check failed")
    print("API /health OK")


def drill(before, original, timeout=300):
    uid = original["metadata"]["uid"]
    spec = original["spec"]
    require(ready(before) and before["sync"]["revision"], "Wait for a healthy sync")
    require(
        label(original) == EXPECTED
        and spec["selector"] == {"app.kubernetes.io/instance": APP},
        "Unexpected Service label or selector",
    )
    health(spec)
    marker = "drift-" + uuid.uuid4().hex[:12]
    start = time.monotonic()
    try:
        changed = change(uid, EXPECTED, marker)
        require(
            label(changed) == marker and changed["spec"] == spec,
            "Drift injection failed",
        )
        print(f"Observed {marker} on {SERVICE}. Waiting for Argo CD...")
        while time.monotonic() - start < timeout:
            current = service()
            require(
                current["metadata"]["uid"] == uid and current["spec"] == spec,
                "Service replaced or routing changed",
            )
            require(
                label(current) in (marker, EXPECTED),
                "Unexpected concurrent label change",
            )
            if label(current) == EXPECTED and repaired(before, application()):
                elapsed = time.monotonic() - start
                health(spec)
                print(
                    f"Argo CD restored {EXPECTED} in {elapsed:.1f}s (observed), Synced and Healthy"
                )
                return
            time.sleep(3)
        raise TimeoutError("No verified automatic repair before timeout")
    except BaseException:
        current = service()
        if current["metadata"]["uid"] == uid and label(current) == marker:
            change(uid, marker, EXPECTED)
            print("Fallback cleanup restored the label. Drill failed.")
        raise


def main():
    server = run(
        *KUBE,
        "config",
        "view",
        "--minify",
        "-o",
        "jsonpath={.clusters[0].cluster.server}",
    )
    require(
        urlparse(server).hostname == "127.0.0.1"
        and run(*KUBE, "get", "nodes", "-o", "name") == f"node/{NODE}",
        "Expected local Kind lab",
    )
    before = application()
    print("Git revision", before["sync"]["revision"])
    drill(before, service())


if __name__ == "__main__":
    main()
