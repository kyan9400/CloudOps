"""Bounded local blue-green health test. Run from the project root."""

import csv
import fcntl
import http.client
import json
import math
import os
import statistics
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

PORT = 18082
PROJECT = "cloudops-bg"
ROOT = Path(".cloudops-history")
SNAPSHOT = ROOT / "soak.json"
GRAFANA = "http://127.0.0.1:3000"
DASHBOARD = "cloudops-soak"


def request(expected=None):
    start = time.monotonic()
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=3)
    try:
        conn.request("GET", "/health")
        response = conn.getresponse()
        slot = response.getheader("X-CloudOps-Slot")
        if slot not in ("green", "blue") or (expected and slot != expected):
            raise RuntimeError(f"Unexpected Nginx slot {slot!r}, expected {expected!r}")
        if response.status != 200 or json.loads(response.read()) != {"status": "ok"}:
            raise RuntimeError(f"Bad health response (HTTP {response.status})")
        return slot, (time.monotonic() - start) * 1000
    finally:
        conn.close()


def inspect(slot):
    env = os.environ.copy()
    if Path("/run/cloudops-docker.sock").exists():
        env.setdefault("DOCKER_HOST", "unix:///run/cloudops-docker.sock")
    data = json.loads(
        subprocess.check_output(
            ["docker", "inspect", f"{PROJECT}-{slot}-1", f"{PROJECT}-proxy-1"],
            env=env,
            timeout=12,
        )
    )
    result = {}
    for name, c in zip(("app", "proxy"), data, strict=True):
        if c["State"]["Health"]["Status"] != "healthy":
            raise RuntimeError(f"{name} unhealthy")
        path = (
            Path(f"/proc/{c['State']['Pid']}/cgroup").read_text().strip().split("::")[1]
        )
        result[name] = (
            c["Id"],
            c["State"]["StartedAt"],
            c["RestartCount"],
            Path("/sys/fs/cgroup") / path.lstrip("/"),
            c["Config"]["Image"],
        )
    return result


def resources(containers):
    result = {}
    for name, (_, _, _, path, _) in containers.items():
        cpu = dict(
            line.split() for line in (path / "cpu.stat").read_text().splitlines()
        )
        result[name] = (
            int(cpu["usage_usec"]),
            int((path / "memory.current").read_text()),
        )
    return result


def percentile(values, p):
    return round(sorted(values)[math.ceil(len(values) * p) - 1], 3) if values else 0


def load(slot, rate, duration, counts, times, stop, stage=None):
    # Docker inspection runs separately so it cannot pause request scheduling.
    pending = set()

    def collect(done):
        for future in done:
            try:
                served, latency = future.result()
                if stage:
                    stage.add(served, latency)
                times.append(latency)
            except Exception:
                counts["errors"] += 1
                raise

    with ThreadPoolExecutor(max_workers=8) as pool:
        start = time.monotonic()
        for i in range(rate * duration):
            if stop.is_set():
                return
            due = start + i / rate
            time.sleep(max(0, due - time.monotonic()))
            done = {f for f in pending if f.done()}
            pending -= done
            collect(done)
            if len(pending) >= 8 or time.monotonic() - due >= 1 / rate:
                counts["skipped"] += 1
            else:
                pending.add(pool.submit(request, None if stage else slot))
        collect(pending)
        time.sleep(max(0, start + duration - time.monotonic()))


def grafana(path):
    with urlopen(GRAFANA + "/api/" + path, timeout=5) as response:
        return json.load(response)


def verify_metrics(timestamp):
    for _ in range(10):
        rows = grafana(
            "datasources/proxy/uid/cloudops/api/v1/query?query=cloudops_soak_timestamp"
        )["data"]["result"]
        if any(abs(float(row["value"][1]) - timestamp) < 0.001 for row in rows):
            return
        time.sleep(2)
    raise RuntimeError(
        "Grafana did not receive this run. Check the deployments exporter."
    )


def publish(row):
    tmp = SNAPSHOT.with_suffix(".tmp")
    tmp.write_text(json.dumps(row))
    tmp.replace(SNAPSHOT)


def verify_containers(initial, current, row):
    if current != initial:
        for name in current:
            row[name + "_restarts"] = current[name][2]
        publish(row)
        raise RuntimeError("Container changed or restarted")


def measure(slot, initial, rate, duration, started, rows, counts, times, stage=None):
    prev = resources(initial)
    last = time.monotonic()
    cursor = 0
    with ThreadPoolExecutor(max_workers=1) as observer:
        check = None
        next_check = last + 15
        # Keep the scheduler in a separate thread and stop it on guard failures.
        stop = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as worker:
            task = worker.submit(load, slot, rate, duration, counts, times, stop, stage)
            try:
                while True:
                    try:
                        task.result(timeout=5)
                    except TimeoutError:
                        if task.done():
                            task.result()
                    if (
                        task.done()
                        and rows
                        and time.monotonic() - last < 0.1
                        and cursor == len(times)
                    ):
                        task.result()
                        break
                    now = time.monotonic()
                    current = resources(initial)
                    end = len(times)
                    window = times[cursor:end]
                    row = dict(
                        started=started,
                        timestamp=time.time(),
                        rps=round(len(window) / (now - last), 3),
                        p95_ms=percentile(window, 0.95),
                        p99_ms=percentile(window, 0.99),
                        **counts,
                    )
                    for name, (cpu, ram) in current.items():
                        row[name + "_cpu"] = round(
                            (cpu - prev[name][0]) / 10000 / (now - last), 3
                        )
                        row[name + "_ram"] = round(ram / 1048576, 3)
                        row[name + "_restarts"] = initial[name][2]
                    if stage:
                        row.update(stage.metrics())
                    rows.append(row)
                    publish(row)
                    prev, last, cursor = current, now, end
                    if check and check.done():
                        verify_containers(initial, check.result(), row)
                        check = None
                    if now >= next_check and check is None and not task.done():
                        check = observer.submit(inspect, slot)
                        next_check = now + 15
                    if row["p95_ms"] > 1000:
                        raise RuntimeError("Window p95 exceeded one second")
                    if len(rows) % 6 == 0:
                        print(
                            f"{end} passed, p95 {row['p95_ms']} ms, RAM {row['app_ram']} MiB"
                        )
                    if task.done():
                        task.result()
                        break
            finally:
                stop.set()
        if check:
            verify_containers(initial, check.result(), rows[-1])
    verify_containers(initial, inspect(slot), rows[-1])
    request(None if stage else slot)
    if stage:
        stage.validate()
    if len(times) < rate * duration * 0.9:
        raise RuntimeError("Throughput below 90% of target")
    verify_metrics(rows[-1]["timestamp"])


def report(
    folder,
    started,
    slot,
    image,
    rate,
    duration,
    rows,
    times,
    counts,
    status,
    stage=None,
):
    end = int(time.time() * 1000)
    link = f"{GRAFANA}/d/{DASHBOARD}/cloudops-soak?from={int(started * 1000)}&to={end}"
    route = f"Local GET /health through {slot} · `{image}`"
    if stage:
        split = stage.metrics()
        (folder / "split.json").write_text(json.dumps(split))
        (folder / "candidate-ms.json").write_text(json.dumps(stage.candidate))
        (folder / "original-ms.json").write_text(json.dumps(stage.original))
        route = (
            f"Canary target {stage.percent}% to {slot} · `{image}`\n\n"
            f"Candidate {len(stage.candidate)} requests ({split['actual_percent']}%) · "
            f"p95 {split['candidate_p95_ms']} ms · Original {len(stage.original)} requests\n\n"
            "The soak status and timings below cover both slots. See comparison.md for the promotion decision."
        )
    summary = [
        "# CloudOps soak test",
        "",
        f"**{status}**",
        "",
        route,
        f"Target {rate} requests/s for {duration} seconds",
        f"Passed {len(times)} · Errors {counts['errors']} · Skipped {counts['skipped']}",
        f"Median {percentile(times, 0.5)} ms · p95 {percentile(times, 0.95)} ms · p99 {percentile(times, 0.99)} ms",
        f"[Grafana]({link})",
        "",
    ]
    if rows:
        elapsed = rows[-1].get("timestamp", started) - started
        if elapsed > 0:
            summary.extend(
                [
                    f"Wall time to last sample {elapsed:.1f} s · {len(times) / elapsed:.2f} successful requests/s (wall clock)",
                    "",
                ]
            )
        with (folder / "samples.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        summary += ["| Measurement | Average | Peak |", "|---|---:|---:|"]
        for key in ("app_cpu", "proxy_cpu", "app_ram", "proxy_ram"):
            values = [r[key] for r in rows]
            summary.append(
                f"| {key} | {statistics.mean(values):.2f} | {max(values):.2f} |"
            )
        summary += ["", "100% CPU equals one core. RAM is MiB including cache."]
    (folder / "latencies-ms.json").write_text(json.dumps(times))
    (folder / "report.md").write_text("\n".join(summary) + "\n")
    print("\n".join(summary))
    print("Report:", folder / "report.md")


def settings():
    rate = int(os.getenv("SOAK_RPS", "15"))
    duration = int(os.getenv("SOAK_SECONDS", "900"))
    if not 1 <= rate <= 40 or not 30 <= duration <= 3600:
        raise SystemExit("Set SOAK_RPS to 1–40 and SOAK_SECONDS to 30–3600")
    return rate, duration


def main(stage=None):
    rate, duration = settings()
    ROOT.mkdir(exist_ok=True)
    with (ROOT / "soak.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        slot, _ = request()
        if stage:
            slot = stage.target
        containers = inspect(slot)
        grafana("dashboards/uid/" + DASHBOARD)
        started = time.time()
        folder = (
            ROOT
            / "soaks"
            / datetime.fromtimestamp(started, UTC).strftime("%Y%m%dT%H%M%SZ")
        )
        folder.mkdir(parents=True)
        rows, times = [], []
        counts = {"errors": 0, "skipped": 0}
        status = "Interrupted"
        print(
            f"Testing {slot} at {rate}/s for {duration}s. {GRAFANA}/d/{DASHBOARD}/cloudops-soak"
        )
        try:
            measure(
                slot, containers, rate, duration, started, rows, counts, times, stage
            )
            status = "PASS · no restarts"
        except Exception as exc:
            if rows:
                rows[-1].update(counts)
                publish(rows[-1])
            status = f"FAIL · {exc}"
            raise
        finally:
            report(
                folder,
                started,
                slot,
                containers["app"][4],
                rate,
                duration,
                rows,
                times,
                counts,
                status,
                stage,
            )

        return folder, {
            "workload": "nginx-health-v1",
            "run": folder.name,
            "image": containers["app"][4],
            "rate": rate,
            "duration": duration,
            "p95_ms": percentile(times, 0.95),
            "rps": len(times) / (rows[-1]["timestamp"] - started),
        }


if __name__ == "__main__":
    main()
