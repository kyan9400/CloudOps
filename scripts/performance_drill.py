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
import uvicorn
from app.main import app

@app.middleware("http")
async def slow_health(request, call_next):
    if request.url.path == "/health":
        await asyncio.sleep(0.120)
    return await call_next(request)

uvicorn.run(app,host="0.0.0.0",port=8000,access_log=False)
"""


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def prepare(folder, image, slow_slot="blue"):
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
    slow_slot = {"rollback": "blue", "promote": None, "fix": "green"}[scenario]
    (folder / "scenario.json").write_text(
        json.dumps({"scenario": scenario, "delayed_slot": slow_slot})
    )
    stack = prepare(folder, image, slow_slot=slow_slot)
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
            print("PASS: blue promoted through all four stages")
            return
        if (folder / "stage-25.json").exists():
            raise RuntimeError("Slow release advanced beyond the first stage")
        reference = verify(folder, result.returncode)
        soak.request("green")
        if original != soak.inspect("green"):
            raise RuntimeError("Original containers changed")
        _, recovery = performance.run()
        (folder / "recovery.json").write_text(json.dumps(recovery))
        if performance.compare(reference, recovery):
            raise RuntimeError("Recovery remains outside performance limits")
        print(f"PASS: original green restored, recovery p95 {recovery['p95_ms']} ms")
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
            "--scenario", choices=["rollback", "promote", "fix"], default="rollback"
        )
        args = parser.parse_args()
        folder = Path(tempfile.mkdtemp(prefix="perf-drill-", dir=soak.ROOT.resolve()))
        exercise(folder, args.scenario)


if __name__ == "__main__":
    main()
