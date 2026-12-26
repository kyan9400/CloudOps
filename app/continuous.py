"""Monitor a local demo warehouse until interrupted or the check count is reached."""

import argparse
import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import httpx

from app.incidents import open_database, open_failures, record_event
from app.synthetic import check_warehouse

FAILURE_THRESHOLD = 3


async def monitor(
    client: httpx.AsyncClient,
    interval: int,
    count: int | None = None,
    *,
    db: sqlite3.Connection | None = None,
    target: str = "demo",
):
    failures = open_failures(db, target) if db is not None else 0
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
        if db is not None:
            record_event(db, target, event, result.outcome, failures, now)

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
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--interval", type=int, default=30, help="seconds between checks"
    )
    parser.add_argument("--count", type=int, help="stop after this many checks")
    parser.add_argument("--db", default="incidents.sqlite3", help="SQLite history file")
    args = parser.parse_args()
    if args.interval < 1 or (args.count is not None and args.count < 1):
        parser.error("interval and count must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    target = f"http://127.0.0.1:{args.port}"
    with closing(open_database(args.db)) as db:
        async with httpx.AsyncClient(
            base_url=target, timeout=5, trust_env=False
        ) as client:
            await monitor(client, args.interval, args.count, db=db, target=target)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
