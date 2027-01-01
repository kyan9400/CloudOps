"""Exercise latency-triggered rollback on a private Compose network."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from scripts import performance, soak

PROJECT = "cloudops-perf"
SLOW = """import asyncio
import os
from pathlib import Path
import uvicorn
from app.main import app

@app.middleware("http")
async def slow_health(request, call_next):
    if request.url.path == "/health":
        if os.getenv("TEMPORARY_DELAY"):
            if not Path("/attempts/stage-10-1.json").exists():
                await asyncio.sleep(0.250)
        else:
            await asyncio.sleep(float(os.getenv("DELAY_SECONDS", "0.120")))
    return await call_next(request)

uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False)
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def prepare(folder, image, slow_slot="blue", transient=False):
    if not re.fullmatch(r"ghcr\.io/kyan9400/cloudops@sha256:[0-9a-f]{64}", image):
        raise ValueError("Expected a digest-pinned local CloudOps release")
    config = json.loads(
        docker(
            "compose",
            "-p",
            PROJECT,
            "-f",
            "compose.blue-green.yaml",
            "config",
            "--format",
            "json",
        )
    )
    services = config["services"]
    services["green"]["image"] = services["blue"]["image"] = image
    if slow_slot:
        services[slow_slot]["command"] = ["python", "-c", SLOW]
        if slow_slot == "blue":
            services[slow_slot]["environment"] = {"DELAY_SECONDS": "0.550"}
    if transient:
        attempts = folder / "attempts"
        attempts.mkdir()
        attempts.chmod(0o755)
        services["blue"].update(
            command=["python", "-c", SLOW],
            environment={"TEMPORARY_DELAY": "1"},
            volumes=[f"{attempts}:/attempts:ro"],
        )
    proxy = services["proxy"]
    proxy["ports"] = ["127.0.0.1::8080"]
    routes = folder / ".blue-green"
    routes.mkdir()
    (routes / "active.conf").write_text("set $slot green;\n")
    proxy["volumes"] = [
        f"{Path('deploy/nginx/nginx.conf').resolve()}:/etc/nginx/nginx.conf:ro",
        f"{routes}:/routes:ro",
    ]
    spec = folder / "compose.blue-green.yaml"
    spec.write_text(json.dumps(config))
    return ["docker", "compose", "-p", PROJECT, "-f", str(spec)]


def verify(folder, code):
    if code != 1 or (folder / "result").read_text().strip() != "rolled_back":
        raise RuntimeError("Rollback was not confirmed")
    reference = json.loads((folder / "baseline.json").read_text())
    slow = json.loads((folder / "stage-10.json").read_text())
    failures = performance.compare(reference, slow)
    if not any(reason.startswith("p95 ") for reason in failures):
        raise RuntimeError("No verified latency failure")
    print(f"Latency regression confirmed: {reference['p95_ms']} -> {slow['p95_ms']} ms")
    return reference


def verify_attempts(folder, expected):
    baseline = json.loads((folder / "baseline.json").read_text())
    paths = sorted((folder / "attempts").glob("stage-10-*.json"))
    outcomes = [
        bool(performance.compare(baseline, json.loads(path.read_text())))
        for path in paths
    ]
    if outcomes != expected:
        raise RuntimeError(f"Unexpected 10% regression results: {outcomes}")


def exercise(folder, scenario):
    promote = scenario != "rollback"
    slot, _ = soak.request()
    image = soak.inspect(slot)["app"][4]
    if docker(
        "ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}"
    ) or docker(
        "network", "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"
    ):
        raise RuntimeError("An existing drill project must be inspected first")
    slow_slot = {"rollback": "blue", "promote": None, "fix": "green", "retry": "green"}[
        scenario
    ]
    (folder / "scenario.json").write_text(
        json.dumps({"scenario": scenario, "delayed_slot": slow_slot})
    )
    stack = prepare(folder, image, slow_slot=slow_slot, transient=scenario == "retry")
    print("Isolated drill:", folder)
    try:
        subprocess.run(
            [*stack, "up", "-d", "--wait", "--wait-timeout", "75", "--pull", "never"],
            check=True,
        )
        address = subprocess.check_output(
            [*stack, "port", "proxy", "8080"], text=True
        ).strip()
        if not re.fullmatch(r"127\.0\.0\.1:[0-9]+", address):
            raise RuntimeError("Missing loopback binding")
        soak.PROJECT, soak.PORT = PROJECT, int(address.split(":")[1])
        print("Drill endpoint:", address)
        soak.request("green")
        original = soak.inspect("green")
        result = subprocess.run(
            [
                "bash",
                "scripts/blue-green.sh",
                "canary-drill" if promote else "perf-drill",
                str(folder),
            ],
            check=False,
            env={**os.environ, "CLOUDOPS_DEPLOY_RESULT": str(folder / "result")},
        )
        if promote:
            result.check_returncode()
            soak.request("blue")
            for percent in (10, 25, 50, 100):
                data = json.loads((folder / f"stage-{percent}.json").read_text())
                if data["target_percent"] != percent:
                    raise RuntimeError("Missing stage evidence")
            if scenario == "retry":
                verify_attempts(folder, [True, False, False])
            print("PASS: blue promoted through all four stages")
            return
        if (folder / "stage-25.json").exists():
            raise RuntimeError("Slow release advanced beyond the first stage")
        verify(folder, result.returncode)
        verify_attempts(folder, [True, True])
        soak.request("green")
        if original != soak.inspect("green"):
            raise RuntimeError("Original containers changed")
        report = json.loads((folder / "recovery-report.json").read_text())
        if report["status"] != "verified":
            raise RuntimeError(f"Original route restored, recovery {report['status']}")
        print("PASS: original green restored, two consecutive recovery checks passed")
    finally:
        subprocess.run([*stack, "down"], check=True)


def main():
    if Path("/run/cloudops-docker.sock").exists():
        os.environ.setdefault("DOCKER_HOST", "unix:///run/cloudops-docker.sock")
    os.environ.update(SOAK_SECONDS="30", SOAK_RPS="15")
    soak.ROOT.mkdir(exist_ok=True)
    with (soak.ROOT / "perf-drill.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        parser = argparse.ArgumentParser()
        parser.add_argument(
            "--scenario",
            choices=["rollback", "promote", "fix", "retry"],
            default="rollback",
        )
        args = parser.parse_args()
        folder = Path(tempfile.mkdtemp(prefix="perf-drill-", dir=soak.ROOT.resolve()))
        exercise(folder, args.scenario)


if __name__ == "__main__":
    main()
