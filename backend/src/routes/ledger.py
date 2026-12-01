from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Path, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.ledger import (
    ActualReadingInput, CorrectionInput, CorrectionItem, ForecastVersionInput,
    MonthItem, ReadingDetail, ReadingItem, VersionItem,
)
from src.services import ledger


router = APIRouter(tags=["Accuracy ledger"])
MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


def _writes_allowed(user, action):
    if not write_allowed(f"ledger:{action}:{user['id']}", 30):
        raise Problem(429, "ledger_limited", "Ledger write quota reached.")


@router.post("/forecast-versions", response_model=VersionItem, status_code=201)
def publish_version(
    data: ForecastVersionInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _writes_allowed(user, "publish")
    return ledger.publish_version(data, user["id"], key)


@router.get("/forecast-versions", response_model=list[VersionItem])
def list_versions(
    cell_date: date,
    slot: Annotated[int, Query(ge=0, le=5000)],
    _user=Depends(current_user),
):
    return ledger.list_versions(cell_date, slot)


@router.post("/forecast-versions/{version_id}/sign", response_model=VersionItem)
def sign_version(
    version_id: UUID,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _writes_allowed(user, "sign")
    return ledger.sign_version(version_id, user["id"], key)


@router.post("/actual-readings", response_model=ReadingItem, status_code=201)
def enter_reading(
    data: ActualReadingInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _writes_allowed(user, "enter")
    return ledger.enter_reading(data, user["id"], key)


@router.get("/actual-readings/{cell_date}/{slot}", response_model=ReadingDetail)
def read_cell(
    cell_date: date,
    slot: Annotated[int, Path(ge=0, le=5000)],
    _user=Depends(current_user),
):
    return ledger.cell_detail(cell_date, slot)


@router.post("/actual-readings/corrections", response_model=CorrectionItem, status_code=201)
def correct_reading(
    data: CorrectionInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _writes_allowed(user, "correct")
    return ledger.correct_reading(data, user["id"], key)


@router.get("/accuracy/months", response_model=list[MonthItem])
def list_months(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return ledger.list_months(limit, offset)


@router.get("/accuracy/months/{month}", response_model=MonthItem)
def month_detail(month: Annotated[str, Path(pattern=MONTH_PATTERN)], _user=Depends(current_user)):
    return ledger.month_detail(month)


@router.post("/accuracy/months/{month}/seal", response_model=MonthItem)
def seal_month(
    month: Annotated[str, Path(pattern=MONTH_PATTERN)],
    user=Depends(require(Role.REVIEWER)),
):
    if not write_allowed(f"ledger:seal:{user['id']}", 12):
        raise Problem(429, "ledger_limited", "Ledger write quota reached.")
    return ledger.seal_month(month, user["id"])
