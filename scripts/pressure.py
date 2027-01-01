"""Local contention signals for completed performance comparisons."""

import time
from pathlib import Path


def snapshot():
    """Linux PSI 'some' totals are cumulative microseconds of stalled work."""
    try:
        totals = []
        for resource in ("cpu", "memory"):
            line = Path("/proc/pressure", resource).read_text().splitlines()[0]
            totals.append(int(line.split("total=")[1]))
        return time.monotonic(), *totals
    except (OSError, IndexError, ValueError):
        return None


def pressure(start, end):
    if not start or not end or end[0] <= start[0]:
        return None
    period = (end[0] - start[0]) * 1_000_000
    delta = [b - a for a, b in zip(start[1:], end[1:], strict=True)]
    if min(delta) < 0:
        return None
    return {
        key: round(100 * value / period, 2)
        for key, value in zip(("cpu", "memory"), delta, strict=True)
    }


def diagnose(reference, current, failures):
    control = current.get("original_p95_ms")
    slower = control and current["p95_ms"] >= max(control * 1.25, control + 5)
    if not failures:
        if slower:
            return "slower_than_control"
        return "within_limits"
    psi = current.get("pressure")
    if not psi:
        return "inconclusive"
    busy = psi["cpu"] >= 50 or psi["memory"] >= 5
    limit = max(reference["p95_ms"] * 1.25, reference["p95_ms"] + 5)
    if slower and current["p95_ms"] >= limit:
        if busy:
            return "mixed"
        if control < limit:
            return "candidate_suspected"
    if busy:
        return "host_pressure_suspected"
    return "inconclusive"
