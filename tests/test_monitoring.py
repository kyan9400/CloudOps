import pytest

from app.monitoring import is_healthy_status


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
