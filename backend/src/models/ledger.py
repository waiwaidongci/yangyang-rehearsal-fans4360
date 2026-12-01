"""Queries for the accuracy ledger. Cell events serialize on a per-cell advisory lock."""
from uuid import uuid4


VERSION_COLS = ("id, cell_date, slot, version_no, forecast_airflow_lps, baseline_airflow_lps, "
                "entry_seq, signed_seq, signed_at, created_at")
READING_COLS = ("id, cell_date, slot, actual_airflow_lps, entry_seq, version_id, "
                "forecast_ae, baseline_ae, booked_month, created_at")
CORRECTION_COLS = ("id, cell_date, slot, previous_airflow_lps, corrected_airflow_lps, "
                   "forecast_delta, baseline_delta, target_month, as_adjustment, created_at")


def lock_cell(conn, cell_date, slot):
    # Serializes publish/sign/entry/correction for one cell so that ledger
    # entry order (入账先后) decides every concurrent case.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"cell:{cell_date}:{slot}",))


def version_by_key(conn, actor, key):
    return conn.execute(
        "SELECT * FROM forecast_versions WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()


def version_by_id(conn, version_id):
    return conn.execute("SELECT * FROM forecast_versions WHERE id=%s", (version_id,)).fetchone()


def versions_for_cell(conn, cell_date, slot):
    return conn.execute(
        f"SELECT * FROM forecast_versions WHERE cell_date=%s AND slot=%s ORDER BY entry_seq",
        (cell_date, slot),
    ).fetchall()


def count_versions(conn, cell_date, slot):
    return conn.execute(
        "SELECT count(*) AS n FROM forecast_versions WHERE cell_date=%s AND slot=%s",
        (cell_date, slot),
    ).fetchone()["n"]


def insert_version(conn, data, baseline, version_no, actor, key):
    return conn.execute(
        f"""INSERT INTO forecast_versions(id, cell_date, slot, version_no, forecast_airflow_lps,
            baseline_airflow_lps, request_key, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {VERSION_COLS}""",
        (uuid4(), data.cell_date, data.slot, version_no, data.forecast_airflow_lps, baseline, key, actor),
    ).fetchone()


def sign_version(conn, version_id, actor, key):
    return conn.execute(
        f"""UPDATE forecast_versions
        SET signed_seq=nextval('ledger_entry_seq'), signed_by=%s, signed_at=now(), sign_request_key=%s
        WHERE id=%s AND signed_seq IS NULL RETURNING {VERSION_COLS}""",
        (actor, key, version_id),
    ).fetchone()


def reading_by_key(conn, actor, key):
    return conn.execute(
        "SELECT * FROM actual_readings WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()


def reading_for_cell(conn, cell_date, slot):
    return conn.execute(
        "SELECT * FROM actual_readings WHERE cell_date=%s AND slot=%s", (cell_date, slot),
    ).fetchone()


def insert_reading(conn, data, version_id, forecast_ae, baseline_ae, booked_month, actor, key):
    return conn.execute(
        f"""INSERT INTO actual_readings(id, cell_date, slot, actual_airflow_lps, version_id,
            forecast_ae, baseline_ae, booked_month, request_key, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {READING_COLS}""",
        (uuid4(), data.cell_date, data.slot, data.actual_airflow_lps, version_id,
         forecast_ae, baseline_ae, booked_month, key, actor),
    ).fetchone()


def update_reading(conn, reading_id, actual, forecast_ae, baseline_ae):
    return conn.execute(
        f"""UPDATE actual_readings SET actual_airflow_lps=%s, forecast_ae=%s, baseline_ae=%s
        WHERE id=%s RETURNING {READING_COLS}""",
        (actual, forecast_ae, baseline_ae, reading_id),
    ).fetchone()


def correction_by_key(conn, actor, key):
    return conn.execute(
        "SELECT * FROM reading_corrections WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()


def insert_correction(conn, reading, data, previous, forecast_delta, baseline_delta,
                      target_month, as_adjustment, actor, key):
    return conn.execute(
        f"""INSERT INTO reading_corrections(id, reading_id, cell_date, slot, previous_airflow_lps,
            corrected_airflow_lps, forecast_delta, baseline_delta, target_month, as_adjustment,
            request_key, created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING {CORRECTION_COLS}""",
        (uuid4(), reading["id"], reading["cell_date"], reading["slot"], previous,
         data.corrected_airflow_lps, forecast_delta, baseline_delta, target_month,
         as_adjustment, key, actor),
    ).fetchone()


def ensure_month(conn, month):
    conn.execute("INSERT INTO accuracy_months(month) VALUES (%s) ON CONFLICT (month) DO NOTHING", (month,))
    return conn.execute("SELECT * FROM accuracy_months WHERE month=%s FOR UPDATE", (month,)).fetchone()


def month_row(conn, month, lock=False):
    clause = " FOR UPDATE" if lock else ""
    return conn.execute(f"SELECT * FROM accuracy_months WHERE month=%s{clause}", (month,)).fetchone()


def first_open_month(conn):
    return conn.execute(
        "SELECT * FROM accuracy_months WHERE NOT sealed ORDER BY month LIMIT 1 FOR UPDATE"
    ).fetchone()


def apply_to_base(conn, month, forecast_delta, baseline_delta, samples=0):
    conn.execute(
        """UPDATE accuracy_months
        SET forecast_ae=forecast_ae+%s, baseline_ae=baseline_ae+%s, samples=samples+%s
        WHERE month=%s""",
        (forecast_delta, baseline_delta, samples, month),
    )


def apply_adjustment(conn, month, forecast_delta, baseline_delta):
    conn.execute(
        """UPDATE accuracy_months
        SET adjustment_forecast_ae=adjustment_forecast_ae+%s,
            adjustment_baseline_ae=adjustment_baseline_ae+%s
        WHERE month=%s""",
        (forecast_delta, baseline_delta, month),
    )


def seal_month(conn, month, actor):
    return conn.execute(
        """UPDATE accuracy_months SET sealed=true, sealed_by=%s, sealed_at=now()
        WHERE month=%s AND NOT sealed RETURNING *""",
        (actor, month),
    ).fetchone()


def list_months(conn, limit, offset):
    return conn.execute(
        "SELECT * FROM accuracy_months ORDER BY month LIMIT %s OFFSET %s", (limit, offset),
    ).fetchall()
