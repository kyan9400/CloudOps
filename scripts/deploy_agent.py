"""Poll the CloudOps main workflow from the local blue-green lab."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from . import deployment_history as history
else:
    import deployment_history as history

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".blue-green" / "agent-attempt"
REPO = "kyan9400/CloudOps"
GH = shutil.which("gh") or "/mnt/c/Program Files/GitHub CLI/gh.exe"
PUBLISH = "Publish verified API image to GHCR"
DIGEST = r"sha256:[0-9a-f]{64}"


def gh(*args):
    return subprocess.check_output(
        [GH, *args], cwd=ROOT, timeout=60, text=True, stdin=subprocess.DEVNULL
    )


def api(path):
    return json.loads(gh("api", f"repos/{REPO}/{path}"))


def completed_main(run, head):
    return (
        re.fullmatch("[a-f0-9]{40}", head)
        and run["head_sha"] == head
        and run["head_branch"] == "main"
        and run["event"] == "push"
        and run["path"] == ".github/workflows/ci.yml"
        and run["status"] == "completed"
    )


def eligible(run, head):
    return completed_main(run, head) and run["conclusion"] == "success"


def alert_failed_publication(run, head):
    if not (
        os.getenv("CLOUDOPS_DEPLOY_TELEGRAM") == "1"
        and completed_main(run, head)
        and run["conclusion"] == "failure"
    ):
        return
    rid, attempt = int(run["id"]), int(run["run_attempt"])
    key = f"{rid}/{attempt}"
    marker = STATE.with_name("publication-alert")
    if marker.exists() and marker.read_text().strip() == key:
        return
    jobs = api(f"actions/runs/{rid}/attempts/{attempt}/jobs")["jobs"]
    failed = any(
        job["name"] == PUBLISH
        and job["conclusion"] == "failure"
        and any(
            step["name"] == "Push commit tag and verify digest"
            and step["conclusion"] == "failure"
            for step in job["steps"]
        )
        for job in jobs
    )
    if not failed or api("commits/main")["sha"] != head:
        return
    if history.notify(
        f"CloudOps · GHCR publication failed\n"
        f"main · {head[:12]} · workflow attempt {attempt}\n"
        f"Push or verification failed. Deployment held.\n"
        f"https://github.com/{REPO}/actions/runs/{rid}/attempts/{attempt}"
    ):
        tmp = marker.with_suffix(".tmp")
        tmp.write_text(key + "\n")
        tmp.replace(marker)
        print(f"Telegram accepted publication failure alert for {key}")


def image_from_log(log, head):
    # Accept only the expected job's Docker output. Never execute log text.
    def one(step, pattern):
        prefix = re.escape(f"{PUBLISH}\t{step}\t")
        matches = re.findall(rf"^{prefix}\S+ {pattern}$", log, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous publication evidence")
        return matches[0]

    image = one("Load and verify tested image", rf"Loaded image ID: ({DIGEST})")
    step = "Push commit tag and verify digest"
    digest = one(step, rf"sha-{head}: digest: ({DIGEST}) size: [0-9]+")
    if one(step, rf"Digest: ({DIGEST})") != digest:
        raise ValueError("Push and pull digests differ")
    return f"ghcr.io/kyan9400/cloudops@{digest}", image


def lab_ready():
    """Refuse other Docker engines before consuming an attempt."""
    try:
        details = subprocess.check_output(
            ["docker", "inspect", "cloudops-bg-proxy-1"],
            cwd=ROOT,
            timeout=10,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        proxy = json.loads(details)[0]
        labels = proxy["Config"]["Labels"]
        return (
            labels["com.docker.compose.project"] == "cloudops-bg"
            and labels["com.docker.compose.service"] == "proxy"
            and proxy["State"]["Health"]["Status"] == "healthy"
            and {"HostIp": "127.0.0.1", "HostPort": "18082"}
            in proxy["NetworkSettings"]["Ports"]["8080/tcp"]
        )
    except (
        OSError,
        ValueError,
        IndexError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ):
        return False


def verified_image(rid, attempt, head):
    jobs = api(f"actions/runs/{rid}/attempts/{attempt}/jobs")["jobs"]
    published = [
        j for j in jobs if j["name"] == PUBLISH and j["conclusion"] == "success"
    ]
    if len(published) != 1:
        raise ValueError("No unique successful GHCR job")
    job = str(int(published[0]["id"]))
    log = gh("run", "view", str(rid), "-R", REPO, "--job", job, "--log")
    return image_from_log(log, head)


def poll(apply, version):
    head = api("commits/main")["sha"]
    runs = api("actions/workflows/ci.yml/runs?branch=main&event=push&per_page=1")
    if not runs["workflow_runs"] or not eligible(runs["workflow_runs"][0], head):
        if apply and runs["workflow_runs"]:
            alert_failed_publication(runs["workflow_runs"][0], head)
        print("No successful release for current main. Holding traffic.")
        return
    run = runs["workflow_runs"][0]
    rid, attempt = int(run["id"]), int(run["run_attempt"])
    key = f"{head} {rid} {attempt}"
    if apply and not lab_ready():
        raise ValueError(
            "Docker cannot verify the CloudOps proxy on 127.0.0.1:18082. Holding traffic."
        )
    if apply and STATE.exists() and STATE.read_text().strip() == key:
        print("Already attempted this release. Leaving traffic unchanged.")
        return
    ref, image = verified_image(rid, attempt, head)
    print(f"Verified run {rid} for {head[:12]}\n{ref}\nImage ID {image}", flush=True)
    if not apply:
        print("Read-only check. No deployment requested.")
        return
    if api("commits/main")["sha"] != head:
        raise ValueError("Main changed during verification")
    with history.record(history.DB, rid, attempt, head, ref) as marker:
        # Record before switching so a crash or rollback cannot trigger a retry loop.
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(key + "\n")
        tmp.replace(STATE)
        subprocess.run(
            ["bash", "scripts/blue-green.sh", "deploy"],
            env=dict(
                os.environ,
                CLOUDOPS_DEPLOY_RESULT=str(marker),
                CLOUDOPS_PERF_DIR=str(
                    history.DB.parent / "releases" / f"{rid}-{attempt}"
                ),
                IMAGE_REF=ref,
                IMAGE_ID=image,
                API_VERSION=version,
            ),
            cwd=ROOT,
            check=True,
            stdin=subprocess.DEVNULL,
        )
    print("Release verified in the local lab.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--watch", action="store_true", help="Poll every five minutes")
    parser.add_argument("--api-version", default="0.1.0")
    args = parser.parse_args()
    STATE.parent.mkdir(exist_ok=True)
    with STATE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.apply:
            history.recover_interrupted(history.DB)
        while True:
            try:
                poll(args.apply, args.api_version)
            except (
                OSError,
                ValueError,
                KeyError,
                history.sqlite3.Error,
                subprocess.SubprocessError,
            ) as error:
                print(f"Agent stopped this attempt: {error}", file=sys.stderr)
                if not args.watch:
                    return 1
            if not args.watch:
                return 0
            time.sleep(300)


if __name__ == "__main__":
    sys.exit(main())
