CREATE INDEX forecast_versions_cell ON forecast_versions (cell_date, slot, entry_seq);
CREATE INDEX actual_readings_booked ON actual_readings (booked_month);
CREATE INDEX reading_corrections_reading ON reading_corrections (reading_id, entry_seq);
CREATE INDEX accuracy_months_open ON accuracy_months (month) WHERE NOT sealed;
