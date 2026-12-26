import asyncio
from http import HTTPStatus

from httpx import ASGITransport, AsyncClient

from warehouse.main import app, scans


def test_warehouse_health():
    async def check_health():
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            response = await client.get("/health")

        assert response.status_code == HTTPStatus.OK
        assert response.json() == {"status": "ok"}

    asyncio.run(check_health())


def submit_scan(**changes):
    payload = {"barcode": "000123", "warehouse_id": "WH-01", "scanner_id": "SCN-01"}
    payload.update(changes)

    async def send():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.post("/scans", json=payload)

    return asyncio.run(send())


def test_register_scan():
    from datetime import UTC, datetime
    from uuid import UUID

    response = submit_scan()
    assert response.status_code == HTTPStatus.CREATED
    receipt = response.json()
    assert receipt["barcode"] == "000123"
    assert receipt["warehouse_id"] == "WH-01"
    assert receipt["scanner_id"] == "SCN-01"
    assert receipt["status"] == "received"
    scan_id = UUID(receipt["scan_id"])
    assert scan_id.version == 4
    assert scans[scan_id].model_dump(mode="json") == receipt
    assert datetime.fromisoformat(receipt["scanned_at"]).tzinfo == UTC
    assert submit_scan().json()["scan_id"] != receipt["scan_id"]


def test_reject_invalid_scans():
    for changes in (
        {"barcode": "   "},
        {"barcode": 123},
        {"warehouse_id": ""},
        {"scanner_id": None},
        {"status": "received"},
    ):
        assert submit_scan(**changes).status_code == HTTPStatus.UNPROCESSABLE_ENTITY
