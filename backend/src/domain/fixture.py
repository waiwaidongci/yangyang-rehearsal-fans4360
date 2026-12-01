"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    angle = 2 * np.pi * i / 12
    occupants = int(21 + 16 * np.sin(angle) + rng.integers(-4, 5))
    airflow = 175 + occupants * 8.1 + 55 * np.cos(angle) + rng.normal(0, 7)
    return {"slot": i, "occupants": occupants, "airflow_lps": airflow}


def sample_rows():
    rng = np.random.default_rng(565)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"rehears-{i + 1:03d}", **values})
    return rows
