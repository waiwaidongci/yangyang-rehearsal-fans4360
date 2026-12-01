"""Ledger orchestration: booking targets, monthly math, corrections, idempotency.

The models layer is replaced by an in-memory fake with the same semantics so
the service rules run without a database.
"""
import itertools
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from src.errors import Problem
from src.schemas.ledger import ActualReadingInput, CorrectionInput, ForecastVersionInput
from src.services import ledger as service


ACTOR = uuid4()
DAY = date(2026, 11, 20)


class FakeLedger:
    def __init__(self):
        self.versions = {}
        self.readings = {}
        self.corrections = {}
        self.months = {}
        self.sequence = itertools.count(1)

    def lock_cell(self, conn, cell_date, slot):
        return None

    def version_by_key(self, conn, actor, key):
        return next((row for row in self.versions.values()
                     if row["created_by"] == actor and row["request_key"] == key), None)

    def version_by_id(self, conn, version_id):
        return self.versions.get(version_id)

    def versions_for_cell(self, conn, cell_date, slot):
        rows = [row for row in self.versions.values()
                if row["cell_date"] == cell_date and row["slot"] == slot]
        return sorted(rows, key=lambda row: row["entry_seq"])

    def count_versions(self, conn, cell_date, slot):
        return len(self.versions_for_cell(conn, cell_date, slot))

    def insert_version(self, conn, data, baseline, version_no, actor, key):
        row = {
            "id": uuid4(), "cell_date": data.cell_date, "slot": data.slot,
            "version_no": version_no, "forecast_airflow_lps": data.forecast_airflow_lps,
            "baseline_airflow_lps": baseline, "entry_seq": next(self.sequence),
            "signed_seq": None, "signed_by": None, "signed_at": None,
            "sign_request_key": None, "request_key": key, "created_by": actor,
            "created_at": datetime.now(timezone.utc),
        }
        self.versions[row["id"]] = row
        return row

    def sign_version(self, conn, version_id, actor, key):
        row = self.versions[version_id]
        row.update(signed_seq=next(self.sequence), signed_by=actor,
                   signed_at=datetime.now(timezone.utc), sign_request_key=key)
        return row

    def reading_by_key(self, conn, actor, key):
        return next((row for row in self.readings.values()
                     if row["created_by"] == actor and row["request_key"] == key), None)

    def reading_for_cell(self, conn, cell_date, slot):
        return self.readings.get((cell_date, slot))

    def insert_reading(self, conn, data, version_id, forecast_ae, baseline_ae, booked_month, actor, key):
        row = {
            "id": uuid4(), "cell_date": data.cell_date, "slot": data.slot,
            "actual_airflow_lps": data.actual_airflow_lps, "entry_seq": next(self.sequence),
            "version_id": version_id, "forecast_ae": forecast_ae, "baseline_ae": baseline_ae,
            "booked_month": booked_month, "request_key": key, "created_by": actor,
            "created_at": datetime.now(timezone.utc),
        }
        self.readings[(data.cell_date, data.slot)] = row
        return row

    def update_reading(self, conn, reading_id, actual, forecast_ae, baseline_ae):
        row = next(row for row in self.readings.values() if row["id"] == reading_id)
        row.update(actual_airflow_lps=actual, forecast_ae=forecast_ae, baseline_ae=baseline_ae)
        return row

    def correction_by_key(self, conn, actor, key):
        return next((row for row in self.corrections.values()
                     if row["created_by"] == actor and row["request_key"] == key), None)

    def insert_correction(self, conn, reading, data, previous, forecast_delta, baseline_delta,
                          target_month, as_adjustment, actor, key):
        row = {
            "id": uuid4(), "reading_id": reading["id"], "cell_date": reading["cell_date"],
            "slot": reading["slot"], "previous_airflow_lps": previous,
            "corrected_airflow_lps": data.corrected_airflow_lps,
            "forecast_delta": forecast_delta, "baseline_delta": baseline_delta,
            "target_month": target_month, "as_adjustment": as_adjustment,
            "request_key": key, "created_by": actor, "created_at": datetime.now(timezone.utc),
        }
        self.corrections[row["id"]] = row
        return row

    def ensure_month(self, conn, month):
        return self.months.setdefault(month, {
            "month": month, "samples": 0, "forecast_ae": 0.0, "baseline_ae": 0.0,
            "adjustment_forecast_ae": 0.0, "adjustment_baseline_ae": 0.0,
            "sealed": False, "sealed_by": None, "sealed_at": None,
        })

    def month_row(self, conn, month, lock=False):
        return self.months.get(month)

    def first_open_month(self, conn):
        open_rows = [row for row in self.months.values() if not row["sealed"]]
        return min(open_rows, key=lambda row: row["month"], default=None)

    def apply_to_base(self, conn, month, forecast_delta, baseline_delta, samples=0):
        row = self.months[month]
        row["forecast_ae"] += forecast_delta
        row["baseline_ae"] += baseline_delta
        row["samples"] += samples

    def apply_adjustment(self, conn, month, forecast_delta, baseline_delta):
        row = self.months[month]
        row["adjustment_forecast_ae"] += forecast_delta
        row["adjustment_baseline_ae"] += baseline_delta

    def seal_month(self, conn, month, actor):
        row = self.months[month]
        row.update(sealed=True, sealed_by=actor, sealed_at=datetime.now(timezone.utc))
        return row

    def list_months(self, conn, limit, offset):
        return sorted(self.months.values(), key=lambda row: row["month"])[offset:offset + limit]


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def fake(monkeypatch):
    fake = FakeLedger()
    monkeypatch.setattr(service, "ledger", fake)
    monkeypatch.setattr(service, "pool", SimpleNamespace(connection=lambda: FakeConnection()))
    monkeypatch.setattr(service, "audit", SimpleNamespace(record=lambda *args: None))
    return fake


def publish(day_offset, slot, forecast, key=None):
    return service.publish_version(
        ForecastVersionInput(cell_date=DAY + timedelta(days=day_offset), slot=slot,
                             forecast_airflow_lps=forecast), ACTOR, key)


def enter(day_offset, slot, actual, key=None):
    return service.enter_reading(
        ActualReadingInput(cell_date=DAY + timedelta(days=day_offset), slot=slot,
                           actual_airflow_lps=actual), ACTOR, key)


def correct(day_offset, slot, corrected, key=None):
    return service.correct_reading(
        CorrectionInput(cell_date=DAY + timedelta(days=day_offset), slot=slot,
                        corrected_airflow_lps=corrected), ACTOR, key)


def test_publish_requires_previous_cycle_reading(fake):
    with pytest.raises(Problem) as caught:
        publish(1, 3, 500.0)
    assert caught.value.status == 422
    assert caught.value.code == "previous_cycle_missing"


def test_unsigned_cell_scores_the_last_published_version(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    publish(1, 3, 520.0)
    reading = enter(1, 3, 510.0)
    assert reading["scored"] is True
    assert reading["forecast_ae"] == 10.0  # last published version: 520
    assert reading["baseline_ae"] == 110.0  # carried-forward reading: 400
    month = fake.months["2026-11"]
    assert month["samples"] == 1
    assert month["forecast_ae"] == 10.0
    assert month["baseline_ae"] == 110.0


def test_first_signed_version_scores(fake):
    enter(0, 3, 400.0)
    first = publish(1, 3, 500.0)
    second = publish(1, 3, 520.0)
    service.sign_version(first["id"], ACTOR, None)
    service.sign_version(second["id"], ACTOR, None)
    reading = enter(1, 3, 510.0)
    assert reading["version_id"] == first["id"]
    assert reading["forecast_ae"] == 10.0  # first signed: 500


def test_sign_off_entered_after_the_reading_does_not_rescore(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    late = publish(1, 3, 520.0)
    reading = enter(1, 3, 510.0)
    service.sign_version(late["id"], ACTOR, None)
    assert reading["forecast_ae"] == 10.0  # still the last published version


def test_resigning_a_version_conflicts(fake):
    enter(0, 3, 400.0)
    version = publish(1, 3, 500.0)
    service.sign_version(version["id"], ACTOR, "sign-1")
    again = service.sign_version(version["id"], ACTOR, "sign-1")
    assert again["signed"] is True
    with pytest.raises(Problem) as caught:
        service.sign_version(version["id"], ACTOR, "sign-2")
    assert caught.value.code == "version_already_signed"


def test_baseline_is_the_previous_cycle_reading_at_publish_time(fake):
    enter(0, 3, 400.0)
    early = publish(1, 3, 500.0)
    correct(0, 3, 450.0)
    late = publish(1, 3, 520.0)
    assert early["baseline_airflow_lps"] == 400.0  # snapshot at publish time
    assert late["baseline_airflow_lps"] == 450.0


def test_each_cell_counts_once_and_entry_retry_is_idempotent(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    first = enter(1, 3, 510.0, key="entry-1")
    retry = enter(1, 3, 510.0, key="entry-1")
    assert retry["id"] == first["id"]
    assert fake.months["2026-11"]["samples"] == 1
    with pytest.raises(Problem) as caught:
        enter(1, 3, 511.0, key="entry-1")
    assert caught.value.code == "request_key_conflict"
    with pytest.raises(Problem) as caught:
        enter(1, 3, 511.0)
    assert caught.value.code == "reading_exists"
    assert fake.months["2026-11"]["samples"] == 1


def test_correction_recomputes_an_unsealed_month(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    enter(1, 3, 510.0)
    correction = correct(1, 3, 530.0)
    assert correction["forecast_delta"] == 20.0  # |500-530| - |500-510|
    assert correction["baseline_delta"] == 20.0  # |400-530| - |400-510|
    assert correction["target_month"] == "2026-11"
    assert correction["as_adjustment"] is False
    month = fake.months["2026-11"]
    assert month["samples"] == 1  # 不加样本数
    assert month["forecast_ae"] == 30.0
    assert month["baseline_ae"] == 130.0
    assert month["adjustment_forecast_ae"] == 0.0


def _scored_december_cell(fake):
    enter(30, 3, 650.0)  # 2026-12-20 actual
    publish(31, 3, 700.0)  # 2026-12-21 forecast
    enter(31, 3, 690.0)  # scored: forecast error 10, baseline error 40


def test_correction_of_sealed_month_books_deltas_to_first_open_month(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    enter(1, 3, 510.0)
    _scored_december_cell(fake)
    service.seal_month("2026-11", ACTOR)
    sealed_before = dict(fake.months["2026-11"])
    correction = correct(1, 3, 530.0)
    assert correction["as_adjustment"] is True
    assert correction["target_month"] == "2026-12"
    assert fake.months["2026-11"] == sealed_before  # 已封的照原数回读
    december = fake.months["2026-12"]
    assert december["adjustment_forecast_ae"] == 20.0
    assert december["adjustment_baseline_ae"] == 20.0
    assert december["samples"] == 1  # 不加样本数


def test_correction_retry_does_not_book_twice(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    enter(1, 3, 510.0)
    _scored_december_cell(fake)
    service.seal_month("2026-11", ACTOR)
    first = correct(1, 3, 530.0, key="fix-1")
    retry = correct(1, 3, 530.0, key="fix-1")
    assert retry["id"] == first["id"]
    assert fake.months["2026-12"]["adjustment_forecast_ae"] == 20.0  # 重试不重复入账
    with pytest.raises(Problem) as caught:
        correct(1, 3, 540.0, key="fix-1")
    assert caught.value.code == "request_key_conflict"


def test_correction_requires_an_entered_reading(fake):
    with pytest.raises(Problem) as caught:
        correct(5, 3, 100.0)
    assert caught.value.status == 404
    assert caught.value.code == "reading_missing"


def test_unscored_reading_correction_has_no_month_effect(fake):
    enter(0, 3, 400.0)
    correction = correct(0, 3, 450.0)
    assert correction["forecast_delta"] is None
    assert correction["target_month"] is None
    assert fake.months == {}
    assert fake.readings[(date(2026, 11, 20), 3)]["actual_airflow_lps"] == 450.0


def test_late_first_entry_for_a_sealed_month_books_the_first_open_month(fake):
    enter(0, 3, 400.0)
    enter(0, 4, 300.0)
    publish(1, 3, 500.0)
    publish(1, 4, 320.0)
    enter(1, 3, 510.0)  # November report exists with one sample
    _scored_december_cell(fake)
    service.seal_month("2026-11", ACTOR)
    reading = enter(1, 4, 330.0)  # late November entry after November sealed
    assert reading["booked_month"] == "2026-12"
    december = fake.months["2026-12"]
    assert december["samples"] == 2
    assert december["forecast_ae"] == 20.0  # own 10 + late-booked 10
    assert december["baseline_ae"] == 70.0  # own 40 + late-booked 30
    assert fake.months["2026-11"]["samples"] == 1


def test_seal_is_idempotent_and_requires_an_existing_month(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    enter(1, 3, 510.0)
    sealed = service.seal_month("2026-11", ACTOR)
    assert sealed["sealed"] is True
    again = service.seal_month("2026-11", ACTOR)
    assert again["sealed"] is True
    with pytest.raises(Problem) as caught:
        service.seal_month("2027-01", ACTOR)
    assert caught.value.code == "month_missing"


def test_month_report_math(fake):
    enter(0, 3, 400.0)
    publish(1, 3, 500.0)
    enter(1, 3, 510.0)
    report = service.month_detail("2026-11")
    assert report["samples"] == 1
    assert report["forecast_mae"] == 10.0
    assert report["baseline_mae"] == 110.0
    assert report["improvement"] == 100.0
    with pytest.raises(Problem) as caught:
        service.month_detail("2027-02")
    assert caught.value.code == "month_missing"
