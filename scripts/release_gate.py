"""Measure the original route and guard a provisional traffic switch."""

import os
import sys
import time
from pathlib import Path

from scripts import performance, recovery, soak
from scripts.canary import Stage


def measure_stage(reference, stage, before):
    """Only a completed comparison can trigger a repeat at the current share."""
    folder = reference.parent
    attempts = folder / "attempts"
    attempts.mkdir(exist_ok=True)
    latest = folder / f"stage-{stage.percent}.json"
    for number, delay in enumerate((0, 5, 10), start=1):
        if delay:
            print(f"Holding {stage.percent}% traffic. Rechecking in {delay}s")
            time.sleep(delay)
            if before != soak.inspect(stage.target):
                raise RuntimeError("Deployment changed between measurements")
            stage = Stage(stage.target, stage.percent)
        evidence = attempts / f"stage-{stage.percent}-{number}.json"
        if evidence.exists():
            raise RuntimeError("Attempt already recorded")
        print(f"Canary {stage.percent}% measurement {number}/3")
        try:
            performance.check(reference, evidence=evidence, stage=stage)
        except performance.Regression:
            latest.write_bytes(evidence.read_bytes())
            if number >= 2:
                raise
            continue
        latest.write_bytes(evidence.read_bytes())
        if number == 2:
            print("Recovery sample passed. Requiring a second consecutive pass.")
            continue
        return


def main(phase, directory, slot, project, port="18082"):
    if project == "cloudops-perf":
        soak.PROJECT, soak.PORT = project, int(port)
    elif project != "cloudops-bg":
        raise ValueError("Unknown deployment lab")
    if slot not in ("blue", "green"):
        raise ValueError("Invalid deployment slot")
    os.environ.update(SOAK_SECONDS="30", SOAK_RPS="15")
    folder = Path(directory)
    if phase == "recovery":
        if recovery.verify(folder, slot) != "verified":
            raise SystemExit("Restored route needs investigation")
        return
    reference = folder / "baseline.json"
    stage = Stage(slot, int(phase[6:])) if phase.startswith("stage-") else None
    expected = None if stage and stage.percent < 100 else slot
    soak.request(expected)
    before = soak.inspect(slot)
    if phase == "baseline":
        performance.baseline(reference)
    elif stage:
        measure_stage(reference, stage, before)
        if stage.percent == 100:
            (folder / "candidate.json").write_bytes(
                (folder / "stage-100.json").read_bytes()
            )
    elif phase == "check":
        performance.check(reference, evidence=folder / "candidate.json")
    else:
        raise ValueError("Unknown performance phase")
    soak.request(expected)
    if before != soak.inspect(slot):
        raise RuntimeError("Deployment changed during performance measurement")


if __name__ == "__main__":
    main(*sys.argv[1:])
