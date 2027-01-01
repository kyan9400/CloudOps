"""Read the agent's deployment history without access to Docker or Telegram."""

import json
import math
import time
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily

from scripts.deployment_history import OUTCOMES, read, recent, rollback_summary

DB = Path("/history/deployments.sqlite3")
app = FastAPI(title="CloudOps deployment history")


class DeploymentMetrics:
    def __init__(self, db):
        self.db = db

    def collect(self):
        counts = CounterMetricFamily(
            "cloudops_deployments",
            "Completed deployments by result",
            labels=["outcome"],
        )
        seconds = CounterMetricFamily(
            "cloudops_deployment_duration_seconds", "Total local rollout seconds"
        )
        latest = GaugeMetricFamily(
            "cloudops_last_deployment_duration_seconds",
            "Most recent completed rollout duration",
        )
        finished = GaugeMetricFamily(
            "cloudops_last_deployment_timestamp_seconds",
            "Last completed rollout, Unix time",
        )
        with closing(read(self.db)) as conn:
            conn.execute("BEGIN")
            totals = {
                r[0]: r[1:]
                for r in conn.execute(
                    "SELECT outcome, count(*), sum(duration) FROM deployments GROUP BY outcome"
                )
            }
            row = conn.execute(
                """SELECT duration,finished FROM deployments
                WHERE outcome IN (?,?,?) ORDER BY finished DESC LIMIT 1""",
                OUTCOMES,
            ).fetchone()
        for outcome in OUTCOMES:
            counts.add_metric([outcome], totals.get(outcome, (0, 0))[0])
        seconds.add_metric([], sum(totals.get(o, (0, 0))[1] for o in OUTCOMES))
        if row:
            latest.add_metric([], row[0])
            finished.add_metric([], row[1])
        yield from (counts, seconds, latest, finished)


def rollback_reports(db):
    with closing(read(db)) as conn:
        row = conn.execute("""SELECT run, attempt, finished FROM deployments
            WHERE source='agent' AND outcome='rolled_back' AND finished IS NOT NULL
            ORDER BY finished DESC LIMIT 1""").fetchone()
    if row:
        yield (
            "agent",
            row[2],
            rollback_summary(db.parent / "releases" / f"{row[0]}-{row[1]}"),
        )
    latest = None
    for marker in db.parent.glob("perf-drill-*/result"):
        try:
            if marker.read_text().strip() != "rolled_back":
                continue
            stamp = marker.stat().st_mtime
        except OSError:
            continue
        if latest is None or stamp > latest[0]:
            latest = (stamp, marker.parent)
    if latest:
        yield "drill", latest[0], rollback_summary(latest[1])


class RollbackMetrics:
    def collect(self):
        info = GaugeMetricFamily(
            "cloudops_rollback_info",
            "Latest rollback assessment by source",
            labels=["scope", "status", "diagnosis", "recovery_diagnosis"],
        )
        when = GaugeMetricFamily(
            "cloudops_rollback_timestamp_seconds",
            "Latest recorded rollback time",
            labels=["scope"],
        )
        latency = GaugeMetricFamily(
            "cloudops_rollback_p95_ms",
            "Latest rollback p95 in milliseconds",
            labels=["scope", "phase"],
        )
        stage = GaugeMetricFamily(
            "cloudops_rollback_stage_percent",
            "Last measured candidate share target",
            labels=["scope"],
        )
        for scope, stamp, data in rollback_reports(DB):
            info.add_metric(
                [scope, data["status"], data["diagnosis"], data["recovery_diagnosis"]],
                1,
            )
            when.add_metric([scope], stamp)
            if data["stage"]:
                stage.add_metric([scope], data["stage"])
            for key in ("baseline", "candidate", "restored"):
                if data[key] is not None:
                    latency.add_metric([scope, key], data[key])
        yield from (info, when, latency, stage)


class SoakMetrics:
    """Expose only recent numeric samples from the local load generator."""

    def collect(self):
        try:
            sample = json.loads(DB.with_name("soak.json").read_text())
        except (OSError, ValueError):
            return
        if not isinstance(sample, dict):
            return
        timestamp = sample.get("timestamp")
        if type(timestamp) not in (int, float) or not 0 <= time.time() - timestamp < 45:
            return
        for key in (
            "timestamp",
            "started",
            "rps",
            "errors",
            "skipped",
            "p95_ms",
            "p99_ms",
            "target_percent",
            "actual_percent",
            "candidate_count",
            "original_count",
            "candidate_p95_ms",
            "app_cpu",
            "proxy_cpu",
            "app_ram",
            "proxy_ram",
            "app_restarts",
            "proxy_restarts",
        ):
            value = sample.get(key)
            if type(value) in (int, float) and 0 <= value < math.inf:
                yield GaugeMetricFamily(
                    "cloudops_soak_" + key, "Local soak test " + key, value=value
                )


@app.get("/deployments")
def history():
    return recent(DB)


@app.get("/metrics")
def metrics():
    registry = CollectorRegistry()
    registry.register(DeploymentMetrics(DB))
    registry.register(SoakMetrics())
    registry.register(RollbackMetrics())
    return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
