"""Exercise the local Nginx rollback path with two existing verified images."""

import os
import subprocess
import time
from contextlib import closing

from scripts import deployment_history as history


def slot_info(slot):
    output = subprocess.check_output(
        [
            "docker",
            "inspect",
            f"cloudops-bg-{slot}-1",
            "--format",
            "{{.Id}} {{.Config.Image}} {{.State.Health.Status}}",
        ],
        text=True,
    )
    container, image, status = output.split()
    if status != "healthy" or not image.startswith("ghcr.io/kyan9400/cloudops@sha256:"):
        raise RuntimeError(f"Expected a healthy pinned CloudOps image in {slot}")
    return container, image


def drill(db, active):
    standby = {"blue": "green", "green": "blue"}[active]
    original, current = slot_info(active)
    candidate, image = slot_info(standby)
    if current == image:
        raise RuntimeError("Two distinct releases are required")
    with closing(history.read(db)) as conn:
        row = conn.execute(
            "SELECT revision FROM deployments WHERE image=? AND outcome='success' "
            "ORDER BY finished DESC LIMIT 1",
            (image,),
        ).fetchone()
    if not row:
        raise RuntimeError(
            "Standby image has no successful deployment in local history"
        )

    run = -(time.time_ns() // 1_000_000)
    print(f"Drill {run}: {active} -> {standby} -> {active}", flush=True)
    try:
        with history.record(db, run, 1, row["revision"], image, drill=True) as marker:
            result = subprocess.run(
                ["bash", "scripts/blue-green.sh", "drill"],
                check=False,
                env=dict(
                    os.environ,
                    DRILL_ORIGINAL=original,
                    DRILL_CANDIDATE=candidate,
                    CLOUDOPS_DEPLOY_RESULT=str(marker),
                ),
                cwd=history.ROOT,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            print(result.stdout, end="", flush=True)
            restored = marker.exists() and marker.read_text().strip() == "rolled_back"
            result.check_returncode()
            raise RuntimeError("Expected the release check to fail")
    except subprocess.CalledProcessError:
        if not (
            restored
            and "API version mismatch" in result.stdout.splitlines()
            and f"Verified active slot {standby}" in result.stdout.splitlines()
        ):
            raise
    print(f"PASS: version mismatch triggered automatic restoration of {active}")


if __name__ == "__main__":
    route = (history.ROOT / ".blue-green/active.conf").read_text().strip()
    drill(history.DB, {"set $slot blue;": "blue", "set $slot green;": "green"}[route])
