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


def get_parcel(barcode):
    async def fetch():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.get(f"/parcels/{barcode}")

    return asyncio.run(fetch())


def test_get_parcel_returns_latest_matching_receipt():
    first = submit_scan(barcode="000789").json()
    assert get_parcel("000789").json() == first
    latest = submit_scan(barcode="000789", scanner_id="SCN-02").json()
    submit_scan(barcode="789")
    response = get_parcel("000789")
    assert response.status_code == HTTPStatus.OK
    assert response.json() == latest


def test_get_unknown_parcel():
    response = get_parcel("NOT-REGISTERED")
    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json() == {"detail": "Parcel not found"}


def test_silent_data_loss(monkeypatch):
    from uuid import UUID, uuid4

    existing = uuid4().hex
    original = submit_scan(barcode=existing).json()
    fresh = uuid4().hex

    with monkeypatch.context() as fault:
        fault.setenv("WAREHOUSE_SIMULATE_DATA_LOSS", "1")
        response = submit_scan(barcode=fresh)
        assert response.status_code == HTTPStatus.CREATED
        assert response.json()["barcode"] == fresh
        assert get_parcel(fresh).status_code == HTTPStatus.NOT_FOUND
        assert UUID(response.json()["scan_id"]) not in scans

        repeated = submit_scan(barcode=existing)
        assert repeated.status_code == HTTPStatus.CREATED
        assert repeated.json()["scan_id"] != original["scan_id"]
        assert get_parcel(existing).json() == original

    retry = submit_scan(barcode=fresh)
    assert get_parcel(fresh).json() == retry.json()


def test_synthetic_retention_preserves_regular_scans(monkeypatch):
    from warehouse import main

    monkeypatch.setattr(main, "SYNTHETIC_LIMIT", 2)
    regular = submit_scan(barcode="REGULAR").json()
    for barcode in ("SYN-a", "SYN-b", "SYN-c"):
        submit_scan(barcode=barcode, warehouse_id="WH-DEMO", scanner_id="CLOUDOPS")
    assert get_parcel("SYN-a").status_code == 404
    assert get_parcel("SYN-b").status_code == 200
    assert get_parcel("REGULAR").json() == regular
