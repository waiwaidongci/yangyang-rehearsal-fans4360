"""Transactional rules for the forecast accuracy ledger."""
from datetime import date

import psycopg

from src.database import pool
from src.domain import accuracy
from src.domain.numeric import number
from src.errors import Problem
from src.models import audit, ledger


def _conflict(error):
    constraint = error.diag.constraint_name or ""
    if "request_key" in constraint:
        return Problem(409, "request_key_conflict", "Use a different idempotency key for this entry.")
    return Problem(409, "duplicate_entry", "An entry for this cell already exists.")


def _require_same(existing, data, fields):
    if any(existing[field] != getattr(data, field) for field in fields):
        raise Problem(409, "request_key_conflict", "Use a different idempotency key for this entry.")


def _first_open_month(conn):
    row = ledger.first_open_month(conn)
    if row is None:
        # No report month is open; book to the current period unless it is sealed too.
        row = ledger.ensure_month(conn, accuracy.month_of(date.today()))
    if row["sealed"]:
        raise Problem(409, "no_open_month", "Every monthly report is sealed; nowhere to book the entry.")
    return row


def _sample_target(conn, month):
    row = ledger.ensure_month(conn, month)
    return row if not row["sealed"] else _first_open_month(conn)


def publish_version(data, actor_id, key):
    with pool.connection() as conn:
        ledger.lock_cell(conn, data.cell_date, data.slot)
        if key:
            existing = ledger.version_by_key(conn, actor_id, key)
            if existing is not None:
                _require_same(existing, data, ("cell_date", "slot", "forecast_airflow_lps"))
                return _version_item(existing)
        previous_date, previous_slot = accuracy.previous_cell(data.cell_date, data.slot)
        carried = ledger.reading_for_cell(conn, previous_date, previous_slot)
        if carried is None:
            raise Problem(
                422, "previous_cycle_missing",
                "Publishing requires the previous cycle's actual reading for the same slot.",
            )
        version_no = ledger.count_versions(conn, data.cell_date, data.slot) + 1
        try:
            version = ledger.insert_version(
                conn, data, carried["actual_airflow_lps"], version_no, actor_id, key)
        except psycopg.errors.UniqueViolation as error:
            raise _conflict(error) from None
        audit.record(conn, actor_id, "ledger.version_published", version["id"], {
            "cell_date": str(data.cell_date), "slot": data.slot, "version_no": version_no,
        })
        return _version_item(version)


def sign_version(version_id, actor_id, key):
    with pool.connection() as conn:
        version = ledger.version_by_id(conn, version_id)
        if version is None:
            raise Problem(404, "version_missing", "Forecast version was not found.")
        ledger.lock_cell(conn, version["cell_date"], version["slot"])
        version = ledger.version_by_id(conn, version_id)
        if version["signed_seq"] is not None:
            if key and version["sign_request_key"] == key:
                return _version_item(version)
            raise Problem(409, "version_already_signed", "This forecast version was already signed.")
        version = ledger.sign_version(conn, version_id, actor_id, key)
        audit.record(conn, actor_id, "ledger.version_signed", version_id, {
            "cell_date": str(version["cell_date"]), "slot": version["slot"],
        })
        return _version_item(version)


def enter_reading(data, actor_id, key):
    with pool.connection() as conn:
        ledger.lock_cell(conn, data.cell_date, data.slot)
        if key:
            existing = ledger.reading_by_key(conn, actor_id, key)
            if existing is not None:
                _require_same(existing, data, ("cell_date", "slot", "actual_airflow_lps"))
                return _reading_item(existing)
        if ledger.reading_for_cell(conn, data.cell_date, data.slot) is not None:
            raise Problem(409, "reading_exists", "Reading already entered; use a correction to amend it.")
        selected = accuracy.select_version(ledger.versions_for_cell(conn, data.cell_date, data.slot))
        version_id = forecast_ae = baseline_ae = booked_month = None
        if selected is not None:
            forecast_ae, baseline_ae = accuracy.absolute_errors(
                selected["forecast_airflow_lps"], selected["baseline_airflow_lps"], data.actual_airflow_lps)
            version_id = selected["id"]
            target = _sample_target(conn, accuracy.month_of(data.cell_date))
            ledger.apply_to_base(conn, target["month"], forecast_ae, baseline_ae, samples=1)
            booked_month = target["month"]
        try:
            reading = ledger.insert_reading(
                conn, data, version_id, forecast_ae, baseline_ae, booked_month, actor_id, key)
        except psycopg.errors.UniqueViolation as error:
            raise _conflict(error) from None
        audit.record(conn, actor_id, "ledger.reading_entered", reading["id"], {
            "cell_date": str(data.cell_date), "slot": data.slot, "scored": version_id is not None,
        })
        return _reading_item(reading)


def correct_reading(data, actor_id, key):
    with pool.connection() as conn:
        if key:
            existing = ledger.correction_by_key(conn, actor_id, key)
            if existing is not None:
                _require_same(existing, data, ("cell_date", "slot", "corrected_airflow_lps"))
                return _correction_item(existing)
        ledger.lock_cell(conn, data.cell_date, data.slot)
        reading = ledger.reading_for_cell(conn, data.cell_date, data.slot)
        if reading is None:
            raise Problem(404, "reading_missing", "No entered reading to correct for this cell.")
        previous = reading["actual_airflow_lps"]
        corrected = data.corrected_airflow_lps
        forecast_ae = reading["forecast_ae"]
        baseline_ae = reading["baseline_ae"]
        forecast_delta = baseline_delta = target_month = None
        as_adjustment = False
        if reading["version_id"] is not None:
            version = ledger.version_by_id(conn, reading["version_id"])
            new_forecast_ae, new_baseline_ae = accuracy.absolute_errors(
                version["forecast_airflow_lps"], version["baseline_airflow_lps"], corrected)
            forecast_delta = new_forecast_ae - forecast_ae
            baseline_delta = new_baseline_ae - baseline_ae
            forecast_ae, baseline_ae = new_forecast_ae, new_baseline_ae
            if forecast_delta or baseline_delta:
                booked = ledger.ensure_month(conn, reading["booked_month"])
                if not booked["sealed"]:
                    # 未封账的月报重算: fold the deltas into the booked month itself.
                    ledger.apply_to_base(conn, booked["month"], forecast_delta, baseline_delta)
                    target_month = booked["month"]
                else:
                    # 已封的照原数回读: book both deltas to the first unsealed month.
                    target = _first_open_month(conn)
                    ledger.apply_adjustment(conn, target["month"], forecast_delta, baseline_delta)
                    target_month = target["month"]
                    as_adjustment = True
            else:
                target_month = reading["booked_month"]
        ledger.update_reading(conn, reading["id"], corrected, forecast_ae, baseline_ae)
        try:
            correction = ledger.insert_correction(
                conn, reading, data, previous, forecast_delta, baseline_delta,
                target_month, as_adjustment, actor_id, key)
        except psycopg.errors.UniqueViolation as error:
            raise _conflict(error) from None
        audit.record(conn, actor_id, "ledger.reading_corrected", reading["id"], {
            "cell_date": str(reading["cell_date"]), "slot": reading["slot"],
            "target_month": target_month, "as_adjustment": as_adjustment,
        })
        return _correction_item(correction)


def seal_month(month, actor_id):
    with pool.connection() as conn:
        row = ledger.month_row(conn, month, lock=True)
        if row is None:
            raise Problem(404, "month_missing", "Monthly report was not found.")
        if not row["sealed"]:
            row = ledger.seal_month(conn, month, actor_id)
            audit.record(conn, actor_id, "ledger.month_sealed", month, {})
        return _month_item(row)


def list_months(limit, offset):
    with pool.connection() as conn:
        return [_month_item(row) for row in ledger.list_months(conn, limit, offset)]


def month_detail(month):
    with pool.connection() as conn:
        row = ledger.month_row(conn, month)
    if row is None:
        raise Problem(404, "month_missing", "Monthly report was not found.")
    return _month_item(row)


def cell_detail(cell_date, slot):
    with pool.connection() as conn:
        reading = ledger.reading_for_cell(conn, cell_date, slot)
        if reading is None:
            raise Problem(404, "reading_missing", "No reading was entered for this cell.")
        version = ledger.version_by_id(conn, reading["version_id"]) if reading["version_id"] else None
    item = _reading_item(reading)
    if version is not None:
        item["version"] = _version_item(version)
    return item


def list_versions(cell_date, slot):
    with pool.connection() as conn:
        return [_version_item(row) for row in ledger.versions_for_cell(conn, cell_date, slot)]


def _version_item(row):
    return {
        "id": row["id"], "cell_date": row["cell_date"], "slot": row["slot"],
        "version_no": row["version_no"], "forecast_airflow_lps": row["forecast_airflow_lps"],
        "baseline_airflow_lps": row["baseline_airflow_lps"], "entry_seq": row["entry_seq"],
        "signed": row["signed_seq"] is not None, "signed_seq": row["signed_seq"],
        "created_at": row["created_at"],
    }


def _reading_item(row):
    return {
        "id": row["id"], "cell_date": row["cell_date"], "slot": row["slot"],
        "actual_airflow_lps": row["actual_airflow_lps"], "scored": row["version_id"] is not None,
        "version_id": row["version_id"], "forecast_ae": row["forecast_ae"],
        "baseline_ae": row["baseline_ae"], "booked_month": row["booked_month"],
        "created_at": row["created_at"],
    }


def _correction_item(row):
    return {
        "id": row["id"], "cell_date": row["cell_date"], "slot": row["slot"],
        "previous_airflow_lps": row["previous_airflow_lps"],
        "corrected_airflow_lps": row["corrected_airflow_lps"],
        "forecast_delta": row["forecast_delta"], "baseline_delta": row["baseline_delta"],
        "target_month": row["target_month"], "as_adjustment": row["as_adjustment"],
        "created_at": row["created_at"],
    }


def _month_item(row):
    samples = row["samples"]
    forecast_total = row["forecast_ae"] + row["adjustment_forecast_ae"]
    baseline_total = row["baseline_ae"] + row["adjustment_baseline_ae"]
    return {
        "month": row["month"], "sealed": row["sealed"], "samples": samples,
        "forecast_ae": number(row["forecast_ae"]), "baseline_ae": number(row["baseline_ae"]),
        "adjustment_forecast_ae": number(row["adjustment_forecast_ae"]),
        "adjustment_baseline_ae": number(row["adjustment_baseline_ae"]),
        "forecast_ae_total": number(forecast_total), "baseline_ae_total": number(baseline_total),
        "forecast_mae": number(forecast_total / samples) if samples else None,
        "baseline_mae": number(baseline_total / samples) if samples else None,
        "improvement": number((baseline_total - forecast_total) / samples) if samples else None,
        "sealed_at": row["sealed_at"],
    }
