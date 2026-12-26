from http import HTTPStatus
from uuid import UUID

from fastapi import FastAPI

from warehouse.schemas import ScanReceipt, ScanRequest

app = FastAPI(title="Warehouse API", version="0.1.0")


scans: dict[UUID, ScanReceipt] = {}


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.post("/scans", status_code=HTTPStatus.CREATED)
def register_scan(scan: ScanRequest) -> ScanReceipt:
    receipt = ScanReceipt(**scan.model_dump())
    scans[receipt.scan_id] = receipt
    return receipt
