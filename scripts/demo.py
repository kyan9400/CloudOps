"""Run the warehouse and monitor in a single, disposable process."""

import asyncio
import os
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from httpx import ASGITransport, AsyncClient

from app.continuous import monitor
from app.incidents import open_database
from app.main import app as api
from warehouse.main import app as warehouse


async def show(db):
    statuses = []

    async def probe(request):
        if request.method == "POST":
            response = await client.get("/health")
            response.raise_for_status()

    async def observe(response):
        statuses.append(response.status_code)

    async with (
        AsyncClient(
            transport=ASGITransport(app=warehouse),
            base_url="http://warehouse",
            event_hooks={"request": [probe], "response": [observe]},
        ) as client,
        AsyncClient(transport=ASGITransport(app=api), base_url="http://api") as history,
    ):
        print("CloudOps  /  Can a successful scan disappear?")
        print("In-process demo   |   Temporary SQLite   |   No network calls\n")
        print("             HTTP status")
        print("Check   Health   POST    GET    Monitor           Result")
        events = []
        for fault, count in [(False, 1), (True, 3), (False, 1)]:
            os.environ["WAREHOUSE_SIMULATE_DATA_LOSS"] = "1" if fault else "0"
            statuses.clear()
            log = StringIO()
            with redirect_stdout(log):
                await monitor(client, interval=0, count=count, db=db)
            for line, health, post, lookup in zip(
                log.getvalue().splitlines(),
                statuses[::3],
                statuses[1::3],
                statuses[2::3],
                strict=True,
            ):
                _, event, outcome, *_ = line.split()
                events.append(event)
                print(
                    f"  {len(events)}      {health}    {post}    {lookup}    {event:<17} {outcome}"
                )
            if fault:
                response = await history.get("/incidents/active")
                response.raise_for_status()
                [incident] = response.json()
                if incident["failures"] != 3 or incident["reason"] != "parcel_missing":
                    raise RuntimeError("Expected three missing parcels")

        response = await history.get(f"/incidents/{incident['id']}")
        response.raise_for_status()
        closed = response.json()
        active = await history.get("/incidents/active")
        active.raise_for_status()
        if (
            events != ["healthy", "warning", "warning", "incident_opened", "recovered"]
            or closed["id"] != incident["id"]
            or closed["recovered_at"] is None
            or active.json()
        ):
            raise RuntimeError("Expected one incident followed by verified recovery")
        print(
            f"\nIncident #{closed['id']}   |   {closed['failures']} failed scans   |   0 active"
        )
        print("Recovery confirmed by reading back a new parcel.")


def main():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "demo.sqlite3"
        os.environ["CLOUDOPS_DB"] = str(path)
        with closing(open_database(path)) as db:
            asyncio.run(show(db))


if __name__ == "__main__":
    main()
