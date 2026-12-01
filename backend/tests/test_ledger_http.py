"""HTTP wiring for the ledger router: auth, validation, status codes, idempotency header."""
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.principal as principal
from src import cache
from src.errors import Problem, configure_errors
from src.middleware import request_context
from src.routes import ledger as ledger_routes
from src.security import issue_token
from src.services import ledger as ledger_service


ANALYST = uuid4()
REVIEWER = uuid4()
READER = uuid4()
USERS = {
    ANALYST: {"id": ANALYST, "username": "analyst", "role": "analyst"},
    REVIEWER: {"id": REVIEWER, "username": "reviewer", "role": "reviewer"},
    READER: {"id": READER, "username": "reader", "role": "reader"},
}


class FakeRedis:
    def eval(self, *args):
        return 1


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(cache, "client", FakeRedis())
    monkeypatch.setattr(principal, "pool",
                        type("Pool", (), {"connection": staticmethod(lambda: FakeConnection())})())
    monkeypatch.setattr(principal, "by_id", lambda conn, user_id: USERS.get(user_id))
    app = FastAPI()
    configure_errors(app)
    app.middleware("http")(request_context)
    app.include_router(ledger_routes.router, prefix="/api")
    return TestClient(app)


def token(user_id):
    return {"Authorization": f"Bearer {issue_token(str(user_id))}"}


def version_payload(**overrides):
    payload = {"cell_date": "2026-11-21", "slot": 3, "forecast_airflow_lps": 500.0}
    payload.update(overrides)
    return payload


def stub_version():
    return {
        "id": uuid4(), "cell_date": date(2026, 11, 21), "slot": 3, "version_no": 1,
        "forecast_airflow_lps": 500.0, "baseline_airflow_lps": 480.0, "entry_seq": 7,
        "signed": False, "signed_seq": None, "created_at": datetime.now(timezone.utc),
    }


def test_writes_require_authentication(client):
    response = client.post("/api/forecast-versions", json=version_payload())
    assert response.status_code == 401


def test_writes_require_the_analyst_role(client):
    response = client.post("/api/forecast-versions", json=version_payload(), headers=token(READER))
    assert response.status_code == 403


def test_publish_passes_payload_and_idempotency_key(client, monkeypatch):
    seen = {}

    def fake_publish(data, actor_id, key):
        seen.update(cell_date=str(data.cell_date), slot=data.slot, key=key, actor=actor_id)
        return stub_version()

    monkeypatch.setattr(ledger_service, "publish_version", fake_publish)
    response = client.post(
        "/api/forecast-versions", json=version_payload(),
        headers={**token(ANALYST), "Idempotency-Key": "pub-1"},
    )
    assert response.status_code == 201
    assert response.json()["version_no"] == 1
    assert seen == {"cell_date": "2026-11-21", "slot": 3, "key": "pub-1", "actor": ANALYST}


def test_publish_validates_the_slot_range(client):
    response = client.post(
        "/api/forecast-versions", json=version_payload(slot=5001), headers=token(ANALYST))
    assert response.status_code == 422


def test_service_problems_keep_their_status_and_code(client, monkeypatch):
    def fake_publish(data, actor_id, key):
        raise Problem(422, "previous_cycle_missing", "No previous cycle reading.")

    monkeypatch.setattr(ledger_service, "publish_version", fake_publish)
    response = client.post("/api/forecast-versions", json=version_payload(), headers=token(ANALYST))
    assert response.status_code == 422
    assert response.json()["code"] == "previous_cycle_missing"
    assert "request_id" in response.json()


def test_month_listing_and_detail(client, monkeypatch):
    month = {
        "month": "2026-11", "sealed": False, "samples": 2, "forecast_ae": 20.0,
        "baseline_ae": 90.0, "adjustment_forecast_ae": 0.0, "adjustment_baseline_ae": 0.0,
        "forecast_ae_total": 20.0, "baseline_ae_total": 90.0, "forecast_mae": 10.0,
        "baseline_mae": 45.0, "improvement": 35.0, "sealed_at": None,
    }
    monkeypatch.setattr(ledger_service, "list_months", lambda limit, offset: [month])
    monkeypatch.setattr(ledger_service, "month_detail", lambda m: month)
    listing = client.get("/api/accuracy/months", headers=token(READER))
    assert listing.status_code == 200
    assert listing.json()[0]["improvement"] == 35.0
    detail = client.get("/api/accuracy/months/2026-11", headers=token(READER))
    assert detail.status_code == 200
    invalid = client.get("/api/accuracy/months/2026-13", headers=token(READER))
    assert invalid.status_code == 422


def test_sealing_requires_the_reviewer_role(client, monkeypatch):
    sealed = {
        "month": "2026-11", "sealed": True, "samples": 2, "forecast_ae": 20.0,
        "baseline_ae": 90.0, "adjustment_forecast_ae": 0.0, "adjustment_baseline_ae": 0.0,
        "forecast_ae_total": 20.0, "baseline_ae_total": 90.0, "forecast_mae": 10.0,
        "baseline_mae": 45.0, "improvement": 35.0,
        "sealed_at": datetime.now(timezone.utc),
    }
    monkeypatch.setattr(ledger_service, "seal_month", lambda month, actor: sealed)
    as_analyst = client.post("/api/accuracy/months/2026-11/seal", headers=token(ANALYST))
    assert as_analyst.status_code == 403
    as_reviewer = client.post("/api/accuracy/months/2026-11/seal", headers=token(REVIEWER))
    assert as_reviewer.status_code == 200


def test_cell_detail_and_version_listing(client, monkeypatch):
    monkeypatch.setattr(ledger_service, "cell_detail",
                        lambda cell_date, slot: {"id": uuid4(), "cell_date": cell_date, "slot": slot,
                                                 "actual_airflow_lps": 510.0, "scored": True,
                                                 "version_id": uuid4(), "forecast_ae": 10.0,
                                                 "baseline_ae": 110.0, "booked_month": "2026-11",
                                                 "created_at": datetime.now(timezone.utc)})
    monkeypatch.setattr(ledger_service, "list_versions", lambda cell_date, slot: [stub_version()])
    detail = client.get("/api/actual-readings/2026-11-21/3", headers=token(READER))
    assert detail.status_code == 200
    assert detail.json()["forecast_ae"] == 10.0
    versions = client.get("/api/forecast-versions?cell_date=2026-11-21&slot=3", headers=token(READER))
    assert versions.status_code == 200
    assert versions.json()[0]["baseline_airflow_lps"] == 480.0


def test_correction_endpoint(client, monkeypatch):
    def fake_correct(data, actor_id, key):
        return {
            "id": uuid4(), "cell_date": data.cell_date, "slot": data.slot,
            "previous_airflow_lps": 510.0, "corrected_airflow_lps": data.corrected_airflow_lps,
            "forecast_delta": 20.0, "baseline_delta": 20.0, "target_month": "2026-12",
            "as_adjustment": True, "created_at": datetime.now(timezone.utc),
        }

    monkeypatch.setattr(ledger_service, "correct_reading", fake_correct)
    response = client.post(
        "/api/actual-readings/corrections",
        json={"cell_date": "2026-11-21", "slot": 3, "corrected_airflow_lps": 530.0},
        headers={**token(ANALYST), "Idempotency-Key": "fix-1"},
    )
    assert response.status_code == 201
    assert response.json()["as_adjustment"] is True


def test_full_app_registers_the_ledger_routes():
    from src.app import app

    paths = {route.path for route in app.routes}
    assert "/api/forecast-versions" in paths
    assert "/api/actual-readings/corrections" in paths
    assert "/api/accuracy/months/{month}/seal" in paths
    app.openapi()  # schema generation must succeed
