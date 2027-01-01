"""Measure the original route and guard a provisional traffic switch."""

import os
import sys
from pathlib import Path

from scripts import performance, soak
from scripts.canary import Stage


def main(phase, directory, slot, project, port="18082"):
    if project == "cloudops-perf":
        soak.PROJECT, soak.PORT = project, int(port)
    elif project != "cloudops-bg":
        raise ValueError("Unknown deployment lab")
    if slot not in ("blue", "green"):
        raise ValueError("Invalid deployment slot")
    os.environ.update(SOAK_SECONDS="30", SOAK_RPS="15")
    folder = Path(directory)
    reference = folder / "baseline.json"
    stage = Stage(slot, int(phase[6:])) if phase.startswith("stage-") else None
    expected = None if stage and stage.percent < 100 else slot
    soak.request(expected)
    before = soak.inspect(slot)
    if phase == "baseline":
        performance.baseline(reference)
    elif stage:
        evidence = folder / f"stage-{stage.percent}.json"
        performance.check(reference, evidence=evidence, stage=stage)
        if stage.percent == 100:
            (folder / "candidate.json").write_bytes(evidence.read_bytes())
    elif phase == "check":
        performance.check(reference, evidence=folder / "candidate.json")
    else:
        raise ValueError("Unknown performance phase")
    soak.request(expected)
    if before != soak.inspect(slot):
        raise RuntimeError("Deployment changed during performance measurement")


if __name__ == "__main__":
    main(*sys.argv[1:])
