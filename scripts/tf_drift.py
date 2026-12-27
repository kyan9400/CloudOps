"""Local Terraform checks and a staging-only memory drift exercise."""

import argparse
import fcntl
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts import deployment_history

ROOT = Path(__file__).resolve().parents[1]
TF = ROOT / "infra/terraform"
STATE = ROOT / ".cloudops-history/terraform-drift"
CONTAINER = "cloudops-tf-staging-api"
DOCKER = ["docker", "--host", "unix:///run/cloudops-docker.sock"]
MESSAGES = {
    0: "CLEAN · no changes",
    1: "CHECK FAILED · inspect the cloudops-drift journal",
    2: "DRIFT · review make tf-plan in Ubuntu",
}


def plan(*options, quiet=False):
    code = subprocess.run(
        [
            "terraform",
            "plan",
            "-input=false",
            "-no-color",
            "-lock-timeout=10s",
            "-detailed-exitcode",
            *options,
        ],
        cwd=TF,
        capture_output=quiet,
        check=False,
        timeout=90,
    ).returncode
    return code if code in (0, 2) else 1


def report(code):
    previous = STATE.read_text().strip() if STATE.exists() else "0"
    if previous == str(code):
        return True
    message = MESSAGES[code] if code else "RECOVERED · no changes"
    if not deployment_history.notify(f"CloudOps · Terraform staging\n{message}"):
        return False
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(f"{code}\n")
    tmp.replace(STATE)
    print("Telegram accepted:", message)
    return True


def monitor():
    try:
        code = plan(quiet=True)
    except (OSError, subprocess.TimeoutExpired):
        code = 1
    print(MESSAGES[code])
    sent = report(code)
    return int(not sent or code == 1)


def inspect():
    raw = subprocess.check_output([*DOCKER, "inspect", CONTAINER], timeout=10)
    item = json.loads(raw)[0]
    return (
        item["Id"],
        item["State"]["StartedAt"],
        item["HostConfig"]["Memory"],
        item["State"]["Health"]["Status"],
    )


def verify_change(document, container_id):
    changes = [
        r for r in document["resource_changes"] if r["change"]["actions"] != ["no-op"]
    ]
    if len(changes) != 1 or changes[0]["address"] != "docker_container.api":
        raise RuntimeError("Expected only the staging container to change")
    change = changes[0]["change"]
    before = change["before"]
    if not (
        change["actions"] == ["update"]
        and before["id"] == container_id
        and before["memory"] == 384
        and change["after"] == dict(before, memory=256)
    ):
        raise RuntimeError("Refusing a plan beyond the staging memory repair")


def memory(container_id, limit):
    subprocess.run(
        [*DOCKER, "update", "--memory", f"{limit}m", container_id],
        check=True,
        timeout=20,
    )


def drill():
    if plan() != 0:
        raise RuntimeError("Resolve existing changes or errors before the drill")
    baseline = inspect()
    cid, started, limit, health = baseline
    if limit != 256 * 1024**2 or health != "healthy":
        raise RuntimeError("Expected healthy staging at 256 MiB")
    state = json.loads(
        subprocess.check_output(["terraform", "show", "-json"], cwd=TF, timeout=30)
    )
    resources = state["values"]["root_module"]["resources"]
    if not any(
        r["address"] == "docker_container.api" and r["values"]["id"] == cid
        for r in resources
    ):
        raise RuntimeError("Docker container does not match Terraform state")
    with tempfile.TemporaryDirectory(dir=STATE.parent) as work:
        path = Path(work) / "repair.tfplan"
        try:
            memory(cid, 384)
            if plan(f"-out={path}") != 2:
                raise RuntimeError("Terraform did not detect the expected change")
            raw = subprocess.check_output(
                ["terraform", "show", "-json", str(path)], cwd=TF, timeout=30
            )
            verify_change(json.loads(raw), cid)
            subprocess.run(
                ["terraform", "apply", "-input=false", "-no-color", str(path)],
                check=True,
                cwd=TF,
                timeout=90,
            )
        finally:
            # Even an interrupted or rejected plan must not leave the injected limit.
            if inspect()[:3] == (cid, started, 384 * 1024**2):
                print(
                    "Restoring the original memory limit directly after drill failure"
                )
                memory(cid, 256)
    if inspect() != baseline or plan() != 0:
        raise RuntimeError("Staging verification failed")
    print("PASS: Terraform restored 256 MiB without replacing or restarting staging")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "monitor", "drill"])
    action = parser.parse_args().action
    os.umask(0o077)
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with STATE.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another drift operation is running. Skipping this check.")
            return 0 if action == "monitor" else 1
        if action == "monitor":
            return monitor()
        if action == "drill":
            drill()
            return 0
        code = plan()
        print(MESSAGES[code])
        return code


if __name__ == "__main__":
    sys.exit(main())
