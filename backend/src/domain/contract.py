"""Input contract for 排练房送风时段预测."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-rehearsal-fans'
TITLE = '排练房送风时段预测'
METHOD = '滞后回归与滚动验证'
TEAM = '今浦公共排练中心设备岗'
WORKFLOW = '将送风实测风量、在场人数和固定时段编码做滞后回归，比较与上一周期读数的预测差距。'
DOWNSTREAM = '输出下一时段风量与留出误差以决定预开机时段。'
RESOURCE = 'fan-intervals'
SAMPLE_FILE = 'rehearsal-fans-wing-b.csv'
MIN_ROWS = 48


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    slot: int = Field(ge=0, le=5000)
    occupants: float = Field(ge=0, le=100)
    airflow_lps: float = Field(ge=0, le=950)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    lags: int = Field(4, ge=2, le=12)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    rows.sort(key=lambda row: row["slot"])
    intervals = [right["slot"] - left["slot"] for left, right in zip(rows, rows[1:])]
    if any(interval != 1 for interval in intervals):
        raise ValueError("Slots must form a gap-free series with one observation per slot.")
    return rows
