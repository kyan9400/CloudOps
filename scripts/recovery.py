"""Check the restored release without changing traffic or relaxing the baseline."""

import json
import subprocess
from http.client import HTTPException

from scripts import performance, soak
from scripts.pressure import diagnose


def verify(folder, slot):
    report = {"slot": slot, "status": "unverified", "samples": []}
    path = folder / "recovery-report.json"
    try:
        reference = json.loads((folder / "baseline.json").read_text())
        soak.request(slot)
        initial = soak.inspect(slot)
        streak = 0
        for n in range(1, 4):
            _, current = performance.run()
            soak.request(slot)
            if current["image"] != reference["image"] or soak.inspect(slot) != initial:
                raise RuntimeError("Restored containers changed")
            failures = performance.compare(reference, current)
            current["failures"] = failures
            current["diagnosis"] = diagnose(reference, current, failures)
            report["samples"].append(current)
            name = "recovery.json" if n == 1 else f"recovery-{n}.json"
            (folder / name).write_text(json.dumps(current, indent=2))
            print(f"Recovery {n}/3: p95 {current['p95_ms']} ms, {current['diagnosis']}")
            streak = 0 if failures else streak + 1
            if streak == 2:
                report["status"] = "verified"
                break
        else:
            report["status"] = "degraded"
    except (
        OSError,
        HTTPException,
        subprocess.SubprocessError,
        RuntimeError,
        ValueError,
        KeyError,
        IndexError,
    ) as exc:
        report["error"] = type(exc).__name__
        print(f"Recovery measurement failed: {exc}")
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Post-rollback performance: {report['status']} ({path})")
    return report["status"]
