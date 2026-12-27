import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from app.synthetic import check_warehouse
from warehouse.main import app


def run_check(transport):
    async def run():
        async with httpx.AsyncClient(
            base_url="http://warehouse.test", transport=transport
        ) as client:
            return await check_warehouse(client)

    return asyncio.run(run())


def test_detect_loss_and_recovery(monkeypatch):
    transport = httpx.ASGITransport(app=app)
    monkeypatch.delenv("WAREHOUSE_SIMULATE_DATA_LOSS", raising=False)
    first = run_check(transport)
    assert first.healthy
    with monkeypatch.context() as fault:
        fault.setenv("WAREHOUSE_SIMULATE_DATA_LOSS", "1")
        lost = run_check(transport)
        assert not lost.healthy
        assert lost.outcome == "parcel_missing"
    retry = run_check(transport)
    assert retry.healthy
    assert len({first.barcode, lost.barcode, retry.barcode}) == 3


@pytest.mark.parametrize(
    "failure",
    [
        "receipt_mismatch",
        "invalid_receipt",
        "timeout",
        "lookup_http_503",
        "registration_http_500",
    ],
)
def test_failed_transactions(failure, monkeypatch):
    receipt = {}
    clock = iter([1.0, 1.25])
    monkeypatch.setattr("app.synthetic.perf_counter", lambda: next(clock))

    def respond(request):
        if request.method == "POST":
            assert request.url.path == "/scans"
            if failure == "registration_http_500":
                return httpx.Response(500)
            if failure == "invalid_receipt":
                return httpx.Response(201, content=b"bad json")
            receipt.update(
                json.loads(request.content), scan_id=str(uuid4()), status="received"
            )
            return httpx.Response(201, json=receipt)
        assert request.url.path == f"/parcels/{receipt['barcode']}"
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        if failure == "lookup_http_503":
            return httpx.Response(503)
        return httpx.Response(200, json={**receipt, "scan_id": str(uuid4())})

    result = run_check(httpx.MockTransport(respond))
    assert not result.healthy
    assert result.outcome == failure
    assert result.duration_ms == 250
