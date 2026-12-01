"""Pure scoring rules: version selection, error pairs, cycle and month mapping."""
from datetime import date

from src.domain import accuracy


def version(entry_seq, signed_seq=None):
    return {"entry_seq": entry_seq, "signed_seq": signed_seq}


def test_no_published_version_scores_nothing():
    assert accuracy.select_version([]) is None


def test_unsigned_versions_score_the_last_published():
    versions = [version(5), version(9), version(7)]
    assert accuracy.select_version(versions)["entry_seq"] == 9


def test_first_signed_version_scores_even_if_not_last_published():
    versions = [version(5), version(6, signed_seq=20), version(7, signed_seq=15), version(8)]
    assert accuracy.select_version(versions)["entry_seq"] == 7


def test_sign_off_after_the_reading_entry_is_absent_so_last_published_scores():
    # A sign-off entered after the measurement never reaches this list: the
    # per-cell ledger lock serializes entries, so only versions committed
    # before the reading entry are visible here (并发按入账先后).
    versions = [version(5), version(6), version(7)]
    assert accuracy.select_version(versions)["entry_seq"] == 7


def test_absolute_errors_use_the_same_actual():
    forecast_ae, baseline_ae = accuracy.absolute_errors(500.0, 430.0, 480.0)
    assert forecast_ae == 20.0
    assert baseline_ae == 50.0


def test_previous_cell_is_same_slot_one_cycle_earlier():
    assert accuracy.previous_cell(date(2026, 3, 1), 4) == (date(2026, 2, 28), 4)


def test_month_mapping():
    assert accuracy.month_of(date(2026, 12, 1)) == "2026-12"
