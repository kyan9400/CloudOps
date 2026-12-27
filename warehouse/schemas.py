from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class ScanRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, str_min_length=1
    )

    barcode: str
    warehouse_id: str
    scanner_id: str


class ScanReceipt(ScanRequest):
    scan_id: UUID = Field(default_factory=uuid4)
    scanned_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: Literal["received"] = "received"
