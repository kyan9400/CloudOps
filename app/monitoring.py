from dataclasses import dataclass
from time import perf_counter

import httpx


@dataclass(frozen=True)
class CheckResult:
    """Elapsed time covers the request through receipt of response headers."""

    status_code: int
    response_time_ms: float

    @property
    def healthy(self) -> bool:
        return is_healthy_status(self.status_code)


def is_healthy_status(status_code: int) -> bool:
    """CloudOps treats only HTTP 2xx responses as healthy."""
    return 200 <= status_code < 300


async def check_url(client: httpx.AsyncClient, url: str) -> CheckResult:
    """Check one trusted URL. Transport errors propagate to the caller."""
    started = perf_counter()
    async with client.stream("GET", url, follow_redirects=False) as response:
        elapsed_ms = (perf_counter() - started) * 1000
        return CheckResult(
            status_code=response.status_code, response_time_ms=elapsed_ms
        )
