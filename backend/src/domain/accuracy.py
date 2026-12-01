"""Scoring rules for the forecast-versus-carry-forward accuracy ledger.

设备岗用同一实测分别考核预测与沿用旧读数(发布时上周期同格读数)的绝对误差。
"""
from datetime import date, timedelta


# 上周期同格 = 前一自然日的同一时段(与滞后回归的季节朴素基线一致,周期为一天的时段循环)。
CYCLE_DAYS = 1

RULES = [
    "同一日期时段可发布多版预测;实测入账前已有签收的按首签版评分,其余按实测前最后发布版",
    "签收与实测并发时按入账先后判定",
    "每格只计一次:预测与发布时上周期同格读数分别对同一实测取绝对误差",
    "更正实测时未封账的月报重算,已封的照原数回读,两项误差的增减记到首个未封账月,"
    "不加样本数,重试不重复入账",
]


def previous_cell(cell_date: date, slot: int):
    """The same slot one cycle earlier, whose reading a new forecast would carry forward."""
    return cell_date - timedelta(days=CYCLE_DAYS), slot


def month_of(cell_date: date) -> str:
    return cell_date.strftime("%Y-%m")


def select_version(versions):
    """Choose the scoring version once the actual reading is entered.

    Every committed version was published before the reading entry and each
    event carries its ledger entry order (入账先后), which also settles
    concurrent sign-off and measurement entries. The first signed version
    scores when any sign-off precedes the entry, otherwise the last
    published version does.
    """
    signed = [version for version in versions if version["signed_seq"] is not None]
    if signed:
        return min(signed, key=lambda version: version["signed_seq"])
    if versions:
        return max(versions, key=lambda version: version["entry_seq"])
    return None


def absolute_errors(forecast: float, baseline: float, actual: float):
    """Forecast and carry-forward baseline errors against the same actual reading."""
    return abs(forecast - actual), abs(baseline - actual)
