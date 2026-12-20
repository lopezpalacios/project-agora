from __future__ import annotations

from fastapi.testclient import TestClient

from agora.api import create_api
from agora.errors import PermissionDenied
from tests.conftest import issue


def _funded(app):
    issue(app, "ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 100_000_00, "treasury funding")
    return app


def test_treasury_projection_reserves_and_investment_limit(app):
    _funded(app)
    app.treasury.add_forecast(
        actor_id="ACT-CORP-A",
        participant_id="CORP-A",
        direction="RECEIPT",
        currency="EUR",
        amount_minor=20_000_00,
        due_date="2026-12-20T00:00:00Z",
        description="expected customer receipt",
    )
    app.treasury.add_forecast(
        actor_id="ACT-CORP-A",
        participant_id="CORP-A",
        direction="PAYMENT",
        currency="EUR",
        amount_minor=30_000_00,
        due_date="2026-12-21T00:00:00Z",
        description="expected supplier payment",
    )
    app.treasury.set_policy(
        actor_id="ACT-CORP-A",
        participant_id="CORP-A",
        currency="EUR",
        min_reserve_minor=40_000_00,
        max_fund_investment_minor=25_000_00,
        fund_redemption_days=2,
    )
    snapshot = app.treasury.snapshot("CORP-A")
    eur = snapshot["currencies"]["EUR"]
    assert eur["available_cash_minor"] == 100_000_00
    assert eur["forecast_receipts_minor"] == 20_000_00
    assert eur["forecast_payments_minor"] == 30_000_00
    assert eur["projected_cash_minor"] == 90_000_00
    assert eur["eligible_surplus_cash_minor"] == 50_000_00
    assert eur["investable_into_mmf_minor"] == 25_000_00
    assert eur["fund_redemption_days"] == 2
    assert eur["currency_exposure_minor"] == 90_000_00
    assert snapshot["fund_positions"] == []


def test_treasury_management_is_scoped_to_participant(app):
    _funded(app)
    try:
        app.treasury.add_forecast(
            actor_id="ACT-CORP-B",
            participant_id="CORP-A",
            direction="RECEIPT",
            currency="EUR",
            amount_minor=100,
            due_date="2026-12-20T00:00:00Z",
            description="not allowed",
        )
        raise AssertionError("expected PermissionDenied")
    except PermissionDenied:
        pass


def test_treasury_api_snapshot_and_forecast_flow(app):
    _funded(app)
    client = TestClient(create_api(app))
    token_a = app.issue_token("ACT-CORP-A")
    token_b = app.issue_token("ACT-CORP-B")
    token_auditor = app.issue_token("ACT-AUDITOR")
    headers = {"Authorization": f"Bearer {token_a}"}
    response = client.post(
        "/treasury/CORP-A/forecasts",
        headers=headers,
        json={
            "direction": "RECEIPT",
            "currency": "EUR",
            "amount": "2500.00",
            "due_date": "2026-12-22T00:00:00Z",
            "description": "API forecast receipt",
        },
    )
    assert response.status_code == 200, response.text
    policy = client.post(
        "/treasury/CORP-A/policies",
        headers=headers,
        json={
            "currency": "EUR",
            "min_reserve_minor": 0,
            "max_fund_investment_minor": 100000,
            "fund_redemption_days": 1,
        },
    )
    assert policy.status_code == 200, policy.text
    snapshot = client.get("/treasury/CORP-A/snapshot", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["currencies"]["EUR"]["forecast_receipts_minor"] == 2500_00
    denied = client.get(
        "/treasury/CORP-A/snapshot",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert denied.status_code == 403
    auditor = client.get(
        "/treasury/CORP-A/snapshot",
        headers={"Authorization": f"Bearer {token_auditor}"},
    )
    assert auditor.status_code == 200
