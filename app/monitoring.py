from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class CheckResult:
    status_code: int

    @property
    def healthy(self) -> bool:
        return is_healthy_status(self.status_code)


def is_healthy_status(status_code: int) -> bool:
    """CloudOps treats only HTTP 2xx responses as healthy."""
    return 200 <= status_code < 300


async def check_url(client: httpx.AsyncClient, url: str) -> CheckResult:
    """Check one trusted URL. Transport errors propagate to the caller."""
    async with client.stream("GET", url, follow_redirects=False) as response:
        return CheckResult(status_code=response.status_code)
