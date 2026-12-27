"""Prepare the verified main image for review in Git. Never touch the cluster."""

import re

from . import deploy_agent as agent

VALUES = agent.ROOT / "deploy/helm/cloudops-api/values-gitops.yaml"


def promote(path):
    original = path.read_text()
    match = re.fullmatch(
        rf"# Verified main run [0-9]+\nimage: (ghcr\.io/kyan9400/cloudops@{agent.DIGEST})\n",
        original,
    )
    if not match:
        raise ValueError("Unexpected GitOps values file. Review it manually.")
    head = agent.api("commits/main")["sha"]
    runs = agent.api("actions/workflows/ci.yml/runs?branch=main&event=push&per_page=1")[
        "workflow_runs"
    ]
    if not runs or not agent.eligible(runs[0], head):
        raise ValueError("No successful publication workflow for current main")
    run = runs[0]
    rid = int(run["id"])
    ref, _ = agent.verified_image(rid, int(run["run_attempt"]), head)
    if agent.api("commits/main")["sha"] != head or path.read_text() != original:
        raise ValueError("Main or the values file changed during verification. Retry.")
    print(f"Verified main {head[:12]} via run {rid}\n{ref}")
    if match[1] == ref:
        print("Already selected. No file change.")
        return
    path.write_text(f"# Verified main run {rid}\nimage: {ref}\n")
    print("Updated local GitOps values only. Review the diff before committing.")


if __name__ == "__main__":
    promote(VALUES)
