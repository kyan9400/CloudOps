def is_healthy_status(status_code: int) -> bool:
    """CloudOps treats only HTTP 2xx responses as healthy."""
    return 200 <= status_code < 300
