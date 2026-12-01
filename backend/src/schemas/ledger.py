from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CellInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    cell_date: date
    slot: int = Field(ge=0, le=5000, strict=True)


class ForecastVersionInput(CellInput):
    forecast_airflow_lps: float = Field(ge=0, le=950, strict=True)


class ActualReadingInput(CellInput):
    actual_airflow_lps: float = Field(ge=0, le=950, strict=True)


class CorrectionInput(CellInput):
    corrected_airflow_lps: float = Field(ge=0, le=950, strict=True)


class VersionItem(BaseModel):
    id: UUID
    cell_date: date
    slot: int
    version_no: int
    forecast_airflow_lps: float
    baseline_airflow_lps: float
    entry_seq: int
    signed: bool
    signed_seq: int | None
    created_at: datetime


class ReadingItem(BaseModel):
    id: UUID
    cell_date: date
    slot: int
    actual_airflow_lps: float
    scored: bool
    version_id: UUID | None
    forecast_ae: float | None
    baseline_ae: float | None
    booked_month: str | None
    created_at: datetime


class ReadingDetail(ReadingItem):
    version: VersionItem | None = None


class CorrectionItem(BaseModel):
    id: UUID
    cell_date: date
    slot: int
    previous_airflow_lps: float
    corrected_airflow_lps: float
    forecast_delta: float | None
    baseline_delta: float | None
    target_month: str | None
    as_adjustment: bool
    created_at: datetime


class MonthItem(BaseModel):
    month: str
    sealed: bool
    samples: int
    forecast_ae: float
    baseline_ae: float
    adjustment_forecast_ae: float
    adjustment_baseline_ae: float
    forecast_ae_total: float
    baseline_ae_total: float
    forecast_mae: float | None
    baseline_mae: float | None
    improvement: float | None
    sealed_at: datetime | None
