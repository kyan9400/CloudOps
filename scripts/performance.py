"""Compare two successful local soak runs using the same workload."""

import json
import math
import sys

from scripts import pressure, soak

ROOT = soak.ROOT / "baselines"


class Regression(SystemExit):
    """A valid measurement exceeded the configured performance limits."""


def validate(result):
    for key in ("p95_ms", "rps", "rate", "duration"):
        value = result.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Invalid {key}")
    for key in ("workload", "run", "image"):
        if not isinstance(result.get(key), str) or not result[key]:
            raise ValueError(f"Missing {key}")


def compare(reference, current):
    validate(reference)
    validate(current)
    if any(reference[k] != current[k] for k in ("workload", "rate", "duration")):
        raise ValueError("Different workloads cannot be compared")
    failures = []
    old = reference["p95_ms"]
    if current["p95_ms"] >= max(old * 1.25, old + 5):
        failures.append("p95 increased by at least 25% and 5 ms")
    if current["rps"] < reference["rps"] * 0.90:
        failures.append("Successful throughput fell by more than 10%")
    return failures


def run(stage=None):
    start = pressure.snapshot()
    folder, result = soak.main(stage)
    result["pressure"] = pressure.pressure(start, pressure.snapshot())
    if stage:
        result.update(stage.metrics())
        result["original_p95_ms"] = (
            soak.percentile(stage.original, 0.95) if len(stage.original) >= 20 else None
        )
        result["aggregate_p95_ms"] = result["p95_ms"]
        result["p95_ms"] = result["candidate_p95_ms"]
        print(
            f"Canary {stage.percent}%: {result['actual_percent']}% observed, candidate p95 {result['p95_ms']} ms"
        )
    validate(result)
    (folder / "performance.json").write_text(json.dumps(result, indent=2) + "\n")
    return folder, result


def baseline(path):
    if path.exists():
        raise SystemExit(
            f"Baseline already exists. Archive it before replacing it: {path}"
        )
    _, result = run()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as f:
        json.dump(result, f, indent=2)
    print("Saved baseline:", path)


def check(path, *, evidence=None, stage=None):
    if not path.is_file():
        raise SystemExit(
            "Run make perf-baseline first with the same SOAK_SECONDS and SOAK_RPS."
        )
    reference = json.loads(path.read_text())
    validate(reference)
    folder, current = run(stage) if stage else run()
    failures = compare(reference, current)
    if stage:
        current["diagnosis"] = pressure.diagnose(reference, current, failures)
        print(f"Canary diagnosis: {current['diagnosis']}, PSI {current['pressure']}")
    if evidence is not None:
        evidence.write_text(json.dumps(current))
    report = [
        "# Performance comparison",
        "",
        "**FAIL**" if failures else "**PASS**",
        "",
        f"Reference {reference['run']} · `{reference['image']}`",
        "",
        f"Candidate {current['run']} · `{current['image']}`",
        "",
        f"GET /health · {current['rate']} requests/s for {current['duration']} seconds",
        "",
        "| Metric | Reference | Candidate | Change |",
        "|---|---:|---:|---:|",
    ]
    if stage:
        report[7:7] = [
            f"Canary {stage.percent}% · observed {current['actual_percent']}% · candidate p95 only · throughput across both slots",
            "",
        ]
    for key, title in (("p95_ms", "p95 (ms)"), ("rps", "Successful requests/s")):
        old, new = reference[key], current[key]
        report.append(f"| {title} | {old:.3f} | {new:.3f} | {new / old - 1:+.1%} |")
    report += ["", *failures, "", "[Current soak report](report.md)"]
    text = "\n".join(report) + "\n"
    (folder / "comparison.md").write_text(text)
    print(text)
    if failures:
        raise Regression("Performance regression detected")


if __name__ == "__main__":
    rate, duration = soak.settings()
    path = ROOT / f"nginx-health-v1-{rate}rps-{duration}s.json"
    {"baseline": baseline, "check": check}[sys.argv[1]](path)
