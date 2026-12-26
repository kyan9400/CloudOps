import asyncio

import httpx
import pytest

from app.monitoring import check_url, is_healthy_status


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (199, False),
        (200, True),
        (204, True),
        (299, True),
        (300, False),
        (404, False),
        (503, False),
    ],
)
def test_is_healthy_status(status_code, expected):
    assert is_healthy_status(status_code) is expected


@pytest.mark.parametrize(
    ("code", "healthy"), [(200, True), (302, False), (404, False), (503, False)]
)
def test_check_url(code, healthy):
    url = "https://service.test/health"

    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == url
        headers = {"Location": "/login"} if code == 302 else {}
        return httpx.Response(code, headers=headers)

    async def probe():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond), follow_redirects=True
        ) as client:
            return await check_url(client, url)

    result = asyncio.run(probe())
    assert result.status_code == code
    assert result.healthy is healthy


@pytest.mark.parametrize("code", [200, 503])
def test_response_time_in_milliseconds(monkeypatch, code):
    now = 10.0
    monkeypatch.setattr("app.monitoring.perf_counter", lambda: now)

    def respond(request):
        nonlocal now
        now += 0.125
        return httpx.Response(code)

    async def probe():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            return await check_url(client, "https://service.test/health")

    result = asyncio.run(probe())
    assert result.response_time_ms == pytest.approx(125.0)
