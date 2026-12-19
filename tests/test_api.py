from __future__ import annotations

from fastapi.testclient import TestClient

from agora.api import create_api


def _token(app, actor: str) -> str:
    return app.issue_token(actor)


def _client(app) -> TestClient:
    return TestClient(create_api(app))


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _issue(client, token, issuer, account, amount):
    return client.post(
        "/deposits/issue",
        headers=_auth(token),
        json={
            "issuer_id": issuer,
            "account_id": account,
            "amount": amount,
            "reference": "api funding",
        },
    )


def test_health_is_public_but_mutations_require_a_token(app):
    client = _client(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert client.get("/actors/me").status_code == 401
    assert client.get("/dashboard").status_code == 200
    assert "Local API bearer token" in client.get("/dashboard").text
    assert "TXN-" not in client.get("/dashboard").text


def test_deposit_and_same_currency_payment_via_api(app):
    client = _client(app)
    eur_ops = _token(app, "ACT-EUR-OPS")
    corp_a = _token(app, "ACT-CORP-A")
    corp_b = _token(app, "ACT-CORP-B")
    auditor = _token(app, "ACT-AUDITOR")

    issued = _issue(client, eur_ops, "LE-EUR-BC", "ACC-CORP-A-EUR", "100000.00")
    assert issued.status_code == 200, issued.text
    assert issued.json()["operation"] == "ISSUANCE"

    body = {
        "transaction_id": "TXN-API-1",
        "originating_corporate": "CORP-A",
        "originating_legal_entity": "LE-CORP-A",
        "source_currency": "EUR",
        "source_amount": "100000.00",
        "beneficiary_corporate": "CORP-D",
        "beneficiary_legal_entity": "LE-CORP-D",
        "delivery_currency": "EUR",
        "conversion_preference": "ORIGINAL_CURRENCY",
        "payment_reference": "API INVOICE",
    }
    submitted = client.post(
        "/payments",
        headers={**_auth(corp_a), "Idempotency-Key": "api-idem-1"},
        json=body,
    )
    assert submitted.status_code == 200, submitted.text
    payload = submitted.json()
    assert payload["payment"]["state"] == "SETTLED"
    assert payload["payment"]["flow"] == "SAME_CURRENCY"
    payment_id = payload["payment"]["id"]

    replay = client.post("/payments", headers=_auth(corp_a), json=body)
    assert replay.status_code == 200
    assert replay.json()["payment"]["id"] == payment_id
    assert replay.json()["replayed"] is True

    fetched = client.get(f"/payments/{payment_id}", headers=_auth(corp_a))
    assert fetched.status_code == 200
    assert client.get(f"/payments/{payment_id}", headers=_auth(corp_b)).status_code == 403
    assert client.get(f"/payments/{payment_id}", headers=_auth(auditor)).status_code == 200
    events = client.get(f"/payments/{payment_id}/events", headers=_auth(corp_a))
    assert events.status_code == 200
    assert [event["event_type"] for event in events.json()][-1] == "payment.settled"
    confirmations = client.get(f"/payments/{payment_id}/confirmations", headers=_auth(corp_a))
    assert confirmations.status_code == 200
    assert len(confirmations.json()) == 2
    evidence = client.get(f"/payments/{payment_id}/evidence", headers=_auth(corp_a))
    assert evidence.status_code == 200
    assert len(evidence.json()) >= 5


def test_fx_quote_acceptance_via_api(app):
    client = _client(app)
    eur_ops = _token(app, "ACT-EUR-OPS")
    usd_ops = _token(app, "ACT-USD-OPS")
    corp_a = _token(app, "ACT-CORP-A")
    assert _issue(client, eur_ops, "LE-EUR-BC", "ACC-CORP-A-EUR", "100000.00").status_code == 200
    assert _issue(client, usd_ops, "LE-USD-BC", "ACC-FX-LP-USD", "200000.00").status_code == 200

    body = {
        "transaction_id": "TXN-API-FX-1",
        "originating_corporate": "CORP-A",
        "originating_legal_entity": "LE-CORP-A",
        "source_currency": "EUR",
        "source_amount": "50000.00",
        "beneficiary_corporate": "CORP-B",
        "beneficiary_legal_entity": "LE-CORP-B",
        "delivery_currency": "USD",
        "conversion_preference": "CONVERT",
        "payment_reference": "API FX",
    }
    submitted = client.post("/payments", headers=_auth(corp_a), json=body)
    assert submitted.status_code == 200, submitted.text
    quote = submitted.json()["quote"]
    payment = submitted.json()["payment"]
    assert payment["state"] == "AWAITING_QUOTE"
    assert quote["reference_rate"] != quote["executable_rate"]
    accepted = client.post(
        f"/payments/{payment['id']}/quotes/{quote['quote_id']}/accept",
        headers=_auth(corp_a),
    )
    assert accepted.status_code == 200, accepted.text
    final = accepted.json()["payment"]
    assert final["state"] == "SETTLED"
    assert final["delivery_amount_minor"] == accepted.json()["quote"]["delivery_amount_minor"]


def test_reconciliation_and_dashboard_data_permissions(app):
    client = _client(app)
    auditor = _token(app, "ACT-AUDITOR")
    corp = _token(app, "ACT-CORP-A")
    denied = client.post("/reconciliation/runs", headers=_auth(corp), json={"scope": "FULL"})
    assert denied.status_code == 403
    run = client.post("/reconciliation/runs", headers=_auth(auditor), json={"scope": "FULL"})
    assert run.status_code == 200
    assert run.json()["status"] in {"MATCHED", "INCOMPLETE", "MISMATCH"}
    runs = client.get("/reconciliation/runs", headers=_auth(auditor))
    assert runs.status_code == 200
    assert runs.json()
    run_id = run.json()["id"]
    assert client.get(f"/reconciliation/runs/{run_id}", headers=_auth(auditor)).status_code == 200
    assert client.get("/dashboard/data", headers=_auth(corp)).status_code == 403
    data = client.get("/dashboard/data", headers=_auth(auditor))
    assert data.status_code == 200
    assert data.json()["payments"]["total"] == 0
    assert client.get("/dashboard/data").status_code == 401


def test_unknown_actor_token_is_rejected(app):
    client = _client(app)
    response = client.post(
        "/deposits/issue",
        headers={"Authorization": "Bearer not-a-real-token"},
        json={
            "issuer_id": "LE-EUR-BC",
            "account_id": "ACC-CORP-A-EUR",
            "amount": "1.00",
            "reference": "nope",
        },
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_iso20022_gateway_ingests_and_retrieves_an_official_fixture(app):
    from pathlib import Path

    client = _client(app)
    auditor = _token(app, "ACT-AUDITOR")
    corporate = _token(app, "ACT-CORP-A")
    xml = Path("tests/fixtures/iso/pain.001.001.09.valid.xml").read_text()
    denied = client.post(
        "/iso20022/messages",
        headers=_auth(corporate),
        json={"xml": xml, "direction": "INBOUND"},
    )
    assert denied.status_code == 403
    ingested = client.post(
        "/iso20022/messages",
        headers=_auth(auditor),
        json={"xml": xml, "direction": "INBOUND"},
    )
    assert ingested.status_code == 200, ingested.text
    result = ingested.json()
    assert result["message_type"] == "pain.001.001.09"
    assert result["accepted"] is True
    assert result["validation"]["xsd_ok"] is True
    assert result["validation"]["business_ok"] is True
    assert result["validation"]["official_scheme_validation"] is False
    record_id = result["record_id"]
    fetched = client.get(f"/iso20022/messages/{record_id}", headers=_auth(auditor))
    assert fetched.status_code == 200
    assert fetched.json()["msg_type"] == "pain.001.001.09"
    lifecycle = client.get(f"/iso20022/messages/{record_id}/lifecycle", headers=_auth(auditor))
    assert lifecycle.status_code == 200
    assert lifecycle.json()["message_type"] == "pain.001.001.09"
    assert lifecycle.json()["status"] == "VALIDATED"
    correlation = result["correlation_id"]
    correlated = client.get(f"/iso20022/correlations/{correlation}", headers=_auth(auditor))
    assert correlated.status_code == 200
    assert [message["msg_type"] for message in correlated.json()] == ["pain.001.001.09"]
