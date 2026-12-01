"""One-step rolling validation and recursive same-slot occupancy forecasts."""
import numpy as np
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


PERIOD = 12


def features(position, slots, attendance, loads, lags):
    angle = 2 * np.pi * (slots[position] % PERIOD) / PERIOD
    return [attendance[position], np.sin(angle), np.cos(angle), *[loads[position - lag] for lag in range(1, lags + 1)]]


def evaluate(rows, params):
    slots = [row["slot"] for row in rows]
    attendance = matrix(rows, ["occupants"]).ravel().tolist()
    loads = matrix(rows, ["airflow_lps"]).ravel().tolist()
    lag = params.lags
    boundary = len(rows) - PERIOD
    design = [features(i, slots, attendance, loads, lag) for i in range(lag, len(rows))]
    model = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    actual = loads[boundary:]
    rolling = []
    for end in range(boundary, len(rows)):
        model.fit(design[:end - lag], loads[lag:end])
        rolling.append(max(0, float(model.predict([design[end - lag]])[0])))
    model.fit(design, loads[lag:])
    baseline = loads[boundary - PERIOD:boundary]
    forecast = []
    for i in range(len(rows), len(rows) + 6):
        slots.append(slots[-1] + 1)
        attendance.append(attendance[i - PERIOD])
        rate = max(0, float(model.predict([features(i, slots, attendance, loads, lag)])[0]))
        loads.append(rate)
        forecast.append({"id": f"slot-{slots[i]}", "slot": slots[i], "assumed_occupants": int(attendance[i]),
                         "forecast_airflow_lps": number(rate), "review": rate >= 480})
    return {
        "metrics": {"holdout_mae": number(mean_absolute_error(actual, rolling)),
                    "seasonal_naive_mae": number(mean_absolute_error(actual, baseline))},
        "diagnostics": {"validation": "expanding one-step windows with observed prior slots",
                        "forecast": "recursive airflow with occupancy carried from the previous cycle", "lags": lag},
        "records": forecast,
    }
