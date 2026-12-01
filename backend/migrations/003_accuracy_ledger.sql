-- Forecast accuracy ledger: published forecast versions, actual readings,
-- corrections and monthly reports comparing forecasts against carried-forward
-- previous-cycle readings. One shared sequence defines ledger entry order
-- (入账先后) across all event tables.
CREATE SEQUENCE ledger_entry_seq;

CREATE TABLE forecast_versions (
    id uuid PRIMARY KEY,
    cell_date date NOT NULL,
    slot integer NOT NULL CHECK (slot BETWEEN 0 AND 5000),
    version_no integer NOT NULL CHECK (version_no >= 1),
    forecast_airflow_lps double precision NOT NULL CHECK (forecast_airflow_lps BETWEEN 0 AND 950),
    -- Previous-cycle same-slot actual as it stood at publish time (发布时上周期同格读数).
    baseline_airflow_lps double precision NOT NULL CHECK (baseline_airflow_lps BETWEEN 0 AND 950),
    entry_seq bigint NOT NULL DEFAULT nextval('ledger_entry_seq'),
    signed_seq bigint,
    signed_by uuid REFERENCES users(id),
    signed_at timestamptz,
    sign_request_key text,
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (cell_date, slot, version_no),
    UNIQUE (created_by, request_key)
);

CREATE TABLE actual_readings (
    id uuid PRIMARY KEY,
    cell_date date NOT NULL,
    slot integer NOT NULL CHECK (slot BETWEEN 0 AND 5000),
    actual_airflow_lps double precision NOT NULL CHECK (actual_airflow_lps BETWEEN 0 AND 950),
    entry_seq bigint NOT NULL DEFAULT nextval('ledger_entry_seq'),
    -- Scoring version chosen at entry time; NULL when no version was published before entry.
    version_id uuid REFERENCES forecast_versions(id),
    forecast_ae double precision,
    baseline_ae double precision,
    -- Month the single sample for this cell was booked into.
    booked_month char(7),
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (cell_date, slot),
    UNIQUE (created_by, request_key)
);

CREATE TABLE reading_corrections (
    id uuid PRIMARY KEY,
    reading_id uuid NOT NULL REFERENCES actual_readings(id),
    cell_date date NOT NULL,
    slot integer NOT NULL CHECK (slot BETWEEN 0 AND 5000),
    previous_airflow_lps double precision NOT NULL,
    corrected_airflow_lps double precision NOT NULL,
    forecast_delta double precision,
    baseline_delta double precision,
    -- Month receiving the deltas; NULL when the reading was never scored.
    target_month char(7),
    -- True when the source month was sealed and the deltas were booked as an
    -- adjustment to the first unsealed month instead of recomputing in place.
    as_adjustment boolean NOT NULL DEFAULT false,
    entry_seq bigint NOT NULL DEFAULT nextval('ledger_entry_seq'),
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key)
);

CREATE TABLE accuracy_months (
    month char(7) PRIMARY KEY CHECK (month ~ '^\d{4}-(0[1-9]|1[0-2])$'),
    samples integer NOT NULL DEFAULT 0 CHECK (samples >= 0),
    forecast_ae double precision NOT NULL DEFAULT 0,
    baseline_ae double precision NOT NULL DEFAULT 0,
    adjustment_forecast_ae double precision NOT NULL DEFAULT 0,
    adjustment_baseline_ae double precision NOT NULL DEFAULT 0,
    sealed boolean NOT NULL DEFAULT false,
    sealed_by uuid REFERENCES users(id),
    sealed_at timestamptz,
    CHECK (sealed = (sealed_at IS NOT NULL))
);
