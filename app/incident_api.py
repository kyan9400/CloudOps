"""Read-only incident history for CloudOps."""

import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi import Path as PathParam
from pydantic import BaseModel

router = APIRouter(prefix="/incidents", tags=["Incidents"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**63 - 1)]


class Incident(BaseModel):
    id: int
    target: str
    reason: str
    detected_at: datetime
    failures: int
    recovered_at: datetime | None
    duration_seconds: float | None


def _read(sql: str, params: tuple[int, ...]) -> list[Incident]:
    path = Path(os.getenv("CLOUDOPS_DB", "incidents.sqlite3")).absolute()
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return [Incident(**dict(row)) for row in db.execute(sql, params)]
    except sqlite3.Error as exc:
        raise HTTPException(503, "Incident history unavailable") from exc


@router.get("")
def history(limit: Limit = 50, offset: Offset = 0) -> list[Incident]:
    return _read(
        "SELECT * FROM incidents ORDER BY detected_at DESC, id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )


@router.get("/active")
def active_incidents(limit: Limit = 50, offset: Offset = 0) -> list[Incident]:
    return _read(
        "SELECT * FROM incidents WHERE recovered_at IS NULL "
        "ORDER BY detected_at DESC, id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )


@router.get("/{incident_id}")
def incident_by_id(
    incident_id: Annotated[int, PathParam(ge=1, le=2**63 - 1)],
) -> Incident:
    rows = _read("SELECT * FROM incidents WHERE id = ?", (incident_id,))
    if not rows:
        raise HTTPException(404, "Incident not found")
    return rows[0]
