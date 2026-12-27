"""Exercise Helm 4 automatic rollback in the isolated local Kind release."""

import ipaddress
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

CHART = Path(__file__).resolve().parents[1] / "deploy/helm/cloudops-api"
READY = "path: /incidents?limit=1"
BAD = "path: /helm-drill-missing-ready"
BIN = Path.home() / ".local/bin"
CONFIG = Path.home() / ".kube/cloudops-kind.yaml"
NAMESPACE = "cloudops-helm"
HELM = [
    BIN / "helm",
    "--kubeconfig",
    CONFIG,
    "--kube-context",
    "kind-cloudops",
    "-n",
    NAMESPACE,
]
KUBE = [
    BIN / "kubectl-1.37",
    "--kubeconfig",
    CONFIG,
    "--context",
    "kind-cloudops",
    "-n",
    NAMESPACE,
    "--request-timeout=30s",
]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(*args, timeout=60):
    return subprocess.check_output(args, text=True, timeout=timeout).rstrip()


def obj(resource):
    return json.loads(run(*KUBE, "get", resource, "-o", "json"))


def history():
    return json.loads(run(*HELM, "history", "lab", "--max", "2", "-o", "json"))


def broken_copy(directory):
    chart = shutil.copytree(CHART, Path(directory) / "broken")
    template = chart / "templates/deployment.yaml"
    source = template.read_text()
    require(source.count(READY) == 1, "Expected exactly one readiness path")
    template.write_text(source.replace(READY, BAD))
    return chart


def verify_candidate(original, candidate):
    require(
        original.count(READY) == 1
        and original.rstrip().replace(READY, BAD) == candidate.rstrip(),
        "Unexpected manifest change. Align the chart with the installed release first.",
    )


def verify_history(start, revisions):
    failed, restored = revisions
    require(
        failed["revision"] == start + 1
        and failed["status"] == "failed"
        and restored["revision"] == start + 2
        and restored["status"] == "deployed"
        and restored.get("rollback_revision") == start,
        "Helm did not confirm automatic rollback to the starting revision",
    )


def readiness_failures(events):
    return {
        e["metadata"]["uid"]
        for e in events
        if e["involvedObject"]["name"].startswith("lab-api-")
        and "Readiness probe failed" in e.get("message", "")
        and "404" in e["message"]
    }


def snapshot():
    deploy = obj("deployment/lab-api")
    spec, status = deploy["spec"], deploy["status"]
    count = spec["replicas"]
    require(
        count >= 1
        and status.get("readyReplicas") == status.get("updatedReplicas") == count
        and spec["strategy"]["rollingUpdate"]["maxUnavailable"] == 0,
        "Lab needs a healthy deployment with maxUnavailable zero",
    )
    claim = obj("pvc/lab-history")
    require(claim["status"]["phase"] == "Bound", "Lab volume is not bound")
    checksum = run(
        *KUBE,
        "exec",
        "deploy/lab-api",
        "-c",
        "api",
        "--",
        "sha256sum",
        "/data/incidents.sqlite3",
    ).split()[0]
    return (count, claim["metadata"]["uid"], claim["spec"]["volumeName"], checksum)


def probe(ip):
    try:
        body = run(
            "docker",
            "--host=unix:///run/cloudops-docker.sock",
            "exec",
            "cloudops-control-plane",
            "curl",
            "--max-time",
            "3",
            "-fsS",
            f"http://{ip}/health",
            timeout=8,
        )
        return json.loads(body) == {"status": "ok"}
    except (subprocess.SubprocessError, ValueError):
        return False


def preflight(chart):
    require(
        run(*KUBE, "get", "nodes", "-o", "name") == "node/cloudops-control-plane",
        "Expected the single-node CloudOps Kind lab",
    )
    release = history()[-1]
    require(
        release["status"] == "deployed"
        and release["chart"].startswith("cloudops-api-"),
        "Expected a deployed CloudOps chart",
    )
    ip = ipaddress.IPv4Address(obj("service/lab-api")["spec"]["clusterIP"])
    require(probe(ip), "Service health check failed before the drill")
    baseline = snapshot()
    original = run(*HELM, "get", "manifest", "lab")
    preview = json.loads(
        run(
            *HELM,
            "upgrade",
            "lab",
            chart,
            "--reuse-values",
            "--dry-run=server",
            "--hide-secret",
            "--no-hooks",
            "-o",
            "json",
        )
    )
    verify_candidate(original, preview["manifest"])
    require(
        preview["version"] == release["revision"] + 1,
        "Release changed during preflight",
    )
    print(
        f"Revision {release['revision']}: {baseline[0]} ready. Only the readiness path will change."
    )
    return release["revision"], ip, baseline, original


def attempt(chart, ip):
    print(
        "Starting the intentionally broken upgrade. Allow 90 seconds for the readiness timeout."
    )
    started = time.monotonic()
    samples = []
    with tempfile.TemporaryFile(mode="w+") as log:
        with subprocess.Popen(
            [
                *HELM,
                "upgrade",
                "lab",
                chart,
                "--reuse-values",
                "--no-hooks",
                "--wait",
                "--timeout",
                "90s",
                "--rollback-on-failure",
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process:
            while process.poll() is None:
                samples.append(probe(ip))
                if not samples[-1]:
                    print(
                        f"Health sample {len(samples)} failed at +{time.monotonic() - started:.1f}s"
                    )
                time.sleep(1)
        log.seek(0)
        output = log.read()
    print(
        f"Helm exited {process.returncode} after {time.monotonic() - started:.1f}s. "
        f"Healthy samples: {sum(samples)}/{len(samples)}"
    )
    if process.returncode == 0 or "context deadline exceeded" not in output:
        raise RuntimeError(
            f"Unexpected upgrade result. Inspect Helm history. {output[-500:]}"
        )
    return samples


def verify_samples(samples):
    require(bool(samples), "No health samples recorded")
    require(
        all(samples),
        f"Availability check failed. {samples.count(False)} of {len(samples)} samples failed.",
    )


def drill():
    with tempfile.TemporaryDirectory(prefix="cloudops-helm-") as directory:
        chart = broken_copy(directory)
        start, ip, baseline, original = preflight(chart)
        seen = readiness_failures(obj("events")["items"])
        samples = attempt(chart, ip)
        verify_history(start, history())
        print(
            f"Failed revision {start + 1}. Helm restored revision {start} as {start + 2}."
        )
        require(
            run(*HELM, "get", "manifest", "lab") == original,
            "Restored manifest differs",
        )
        require(snapshot() == baseline, "Replica count, database or volume changed")
        require(probe(ip), "Service did not recover")
        print(run(*HELM, "test", "lab", "--timeout", "3m", timeout=210))
        require(
            readiness_failures(obj("events")["items"]) - seen,
            "No new readiness 404 event",
        )
        print(
            "Rollback verified. Readiness failed with 404 and the original manifest, replica count, volume and database were restored."
        )
        verify_samples(samples)
        print("All sampled health requests passed.")


if __name__ == "__main__":
    try:
        drill()
    except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
        raise SystemExit(f"Drill failed. {exc}") from exc
