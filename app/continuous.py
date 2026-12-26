"""Monitor a local demo warehouse until interrupted or the check count is reached."""

import argparse
import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import httpx
from prometheus_client import start_http_server

from app.incidents import open_database, open_failures, record_event
from app.metrics import MonitorMetrics
from app.synthetic import check_warehouse

FAILURE_THRESHOLD = 3


async def monitor(
    client: httpx.AsyncClient,
    interval: int,
    count: int | None = None,
    *,
    db: sqlite3.Connection | None = None,
    target: str = "demo",
    metrics: MonitorMetrics | None = None,
):
    failures = open_failures(db, target) if db is not None else 0
    if metrics:
        metrics.active.set(int(failures >= FAILURE_THRESHOLD))
    completed = 0
    while count is None or completed < count:
        result = await check_warehouse(client)
        completed += 1
        if result.healthy:
            event = "recovered" if failures >= FAILURE_THRESHOLD else "healthy"
            failures = 0
        else:
            failures += 1
            if failures < FAILURE_THRESHOLD:
                event = "warning"
            elif failures == FAILURE_THRESHOLD:
                event = "incident_opened"
            else:
                event = "ongoing"

        now = datetime.now(UTC)
        recovery = None
        if db is not None:
            recovery = record_event(db, target, event, result.outcome, failures, now)
        if metrics:
            metrics.observe(result, failures >= FAILURE_THRESHOLD, recovery)

        print(
            now.isoformat(timespec="seconds"),
            event,
            result.outcome,
            f"failures={failures}",
            result.barcode,
            f"{result.duration_ms:.1f}ms",
            flush=True,
        )
        if count is None or completed < count:
            await asyncio.sleep(interval)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warehouse-host", default="127.0.0.1")
    parser.add_argument("--metrics-host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--interval", type=int, default=30, help="seconds between checks"
    )
    parser.add_argument("--count", type=int, help="stop after this many checks")
    parser.add_argument("--db", default="incidents.sqlite3", help="SQLite history file")
    parser.add_argument(
        "--metrics-port", type=int, help="Expose local Prometheus metrics on this port"
    )
    args = parser.parse_args()
    metrics = None
    if args.metrics_port is not None:
        if not 1 <= args.metrics_port <= 65535 or args.metrics_port == args.port:
            parser.error(
                "Choose a valid metrics port different from the warehouse port"
            )
        metrics = MonitorMetrics()
    if args.interval < 1 or (args.count is not None and args.count < 1):
        parser.error("interval and count must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    target = f"http://{args.warehouse_host}:{args.port}"
    if metrics:
        server, thread = start_http_server(
            args.metrics_port, addr=args.metrics_host, registry=metrics.registry
        )
    try:
        with closing(open_database(args.db)) as db:
            async with httpx.AsyncClient(
                base_url=target, timeout=5, trust_env=False
            ) as client:
                await monitor(
                    client,
                    args.interval,
                    args.count,
                    db=db,
                    target=target,
                    metrics=metrics,
                )
    finally:
        if metrics:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
