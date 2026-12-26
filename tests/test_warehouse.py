import asyncio
from http import HTTPStatus

from httpx import ASGITransport, AsyncClient

from warehouse.main import app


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
