import os
from http import HTTPStatus
from uuid import UUID

from fastapi import FastAPI, HTTPException

from warehouse.schemas import ScanReceipt, ScanRequest

app = FastAPI(title="Warehouse API", version="0.1.0")


scans: dict[UUID, ScanReceipt] = {}
latest_scan_ids: dict[str, UUID] = {}


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/scans", status_code=HTTPStatus.CREATED)
def register_scan(scan: ScanRequest) -> ScanReceipt:
    receipt = ScanReceipt(**scan.model_dump())
    # Demo fault: acknowledge the scan without updating either inventory index.
    if os.getenv("WAREHOUSE_SIMULATE_DATA_LOSS") == "1":
        return receipt

    scans[receipt.scan_id] = receipt
    latest_scan_ids[receipt.barcode] = receipt.scan_id
    return receipt


@app.get("/parcels/{barcode}")
def get_parcel(barcode: str) -> ScanReceipt:
    """Return the most recently registered scan for this barcode."""
    scan_id = latest_scan_ids.get(barcode)
    if scan_id is None:
        raise HTTPException(status_code=HTTPStatus.NOT_FOUND, detail="Parcel not found")
    return scans[scan_id]
