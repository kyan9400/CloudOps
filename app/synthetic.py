"""Run one synthetic scan against a trusted demo warehouse."""

import argparse
import asyncio
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID, uuid4

import httpx


@dataclass(frozen=True)
class TransactionResult:
    barcode: str
    outcome: str
    duration_ms: float

    @property
    def healthy(self) -> bool:
        return self.outcome == "verified"


async def _scan_and_verify(client: httpx.AsyncClient, barcode: str) -> str:
    payload = {"barcode": barcode, "warehouse_id": "WH-DEMO", "scanner_id": "CLOUDOPS"}
    posted = await client.post("/scans", json=payload, follow_redirects=False)
    if posted.status_code != 201:
        return f"registration_http_{posted.status_code}"

    receipt = posted.json()
    if not isinstance(receipt, dict) or not isinstance(receipt.get("scan_id"), str):
        return "invalid_receipt"
    UUID(receipt["scan_id"])
    if receipt.get("status") != "received" or any(
        receipt.get(key) != value for key, value in payload.items()
    ):
        return "receipt_mismatch"

    fetched = await client.get(f"/parcels/{barcode}", follow_redirects=False)
    if fetched.status_code == 404:
        return "parcel_missing"
    if fetched.status_code != 200:
        return f"lookup_http_{fetched.status_code}"
    return "verified" if fetched.json() == receipt else "receipt_mismatch"


async def check_warehouse(client: httpx.AsyncClient) -> TransactionResult:
    """Time the complete write and read-back, including failed attempts."""
    barcode = f"SYN-{uuid4().hex}"
    started = perf_counter()
    try:
        outcome = await _scan_and_verify(client, barcode)
    except httpx.TimeoutException:
        outcome = "timeout"
    except httpx.RequestError:
        outcome = "request_error"
    except ValueError:
        outcome = "invalid_receipt"
    return TransactionResult(barcode, outcome, (perf_counter() - started) * 1000)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{args.port}", timeout=5, trust_env=False
    ) as client:
        result = await check_warehouse(client)
    print(f"{result.outcome} {result.barcode} {result.duration_ms:.1f} ms")
    return 0 if result.healthy else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
