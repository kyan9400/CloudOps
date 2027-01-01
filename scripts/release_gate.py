"""Measure the original route and guard a provisional traffic switch."""

import os
import sys
from pathlib import Path

from scripts import performance, soak


def main(phase, directory, slot, project):
    if project == "cloudops-perf":
        soak.PROJECT, soak.PORT = project, 18083
    elif project != "cloudops-bg":
        raise ValueError("Unknown deployment lab")
    if slot not in ("blue", "green"):
        raise ValueError("Invalid deployment slot")
    os.environ.update(SOAK_SECONDS="30", SOAK_RPS="15")
    folder = Path(directory)
    reference = folder / "baseline.json"
    soak.request(slot)
    before = soak.inspect(slot)
    if phase == "baseline":
        performance.baseline(reference)
    elif phase == "check":
        performance.check(reference, evidence=folder / "candidate.json")
    else:
        raise ValueError("Unknown performance phase")
    soak.request(slot)
    if before != soak.inspect(slot):
        raise RuntimeError("Deployment changed during performance measurement")


if __name__ == "__main__":
    main(*sys.argv[1:])
