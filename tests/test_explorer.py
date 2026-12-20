from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agora.api import create_api
from tests.conftest import instruction

ISO_FIXTURE = Path("tests/fixtures/iso/pain.001.001.09.valid.xml")


def _client(app) -> TestClient:
    return TestClient(create_api(app))


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _submit(app, **overrides):
    values = {
        "transaction_id": "TXN-EXPLORER-1",
        "reference": "EXPLORER-REFERENCE",
    }
    values.update(overrides)
    return app.payments.submit(instruction(**values), "ACT-CORP-A").payment


def _search(client, token, query, limit=None):
    params = {"q": query}
    if limit is not None:
        params["limit"] = limit
    response = client.get("/explorer/search", params=params, headers=_auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def _payment_for(app, payment_id):
    payment = app.store.get_payment(payment_id)
    assert payment is not None
    return payment


def test_explorer_pages_are_data_free_shells_and_dashboard_links_to_them(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-PAGE-1")
    client = _client(app)
    explorer = client.get("/explorer")
    platform = client.get("/platform")
    dashboard = client.get("/dashboard")
    root = client.get("/")
    assert explorer.status_code == 200
    assert "Audit access" in explorer.text
    assert 'id="search-form"' in explorer.text
    assert payment.transaction_id not in explorer.text
    assert platform.status_code == 200
    assert "Audit access" in platform.text
    assert 'id="refresh-now"' in platform.text
    assert payment.transaction_id not in platform.text
    assert dashboard.status_code == 200
    assert 'href="/explorer"' in dashboard.text
    assert 'href="/platform"' in dashboard.text
    assert root.status_code == 200
    assert root.json()["explorer"] == "/explorer"
    assert root.json()["platform"] == "/platform"


def test_explorer_access_roles_validation_and_unknown_records(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-AUTH-1")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    corporate = app.issue_token("ACT-CORP-A")
    ops = app.issue_token("ACT-EUR-OPS")

    assert client.get("/explorer/search?q=EXPLORER").status_code == 401
    denied = client.get("/explorer/search?q=EXPLORER", headers=_auth(corporate))
    assert denied.status_code == 403
    assert client.get("/platform/topology").status_code == 401
    assert client.get("/platform/topology", headers=_auth(corporate)).status_code == 403
    assert client.get("/explorer/search?q=EXPLORER", headers=_auth(ops)).status_code == 200
    short = client.get("/explorer/search?q=a", headers=_auth(auditor))
    assert short.status_code == 422
    assert short.json()["error"]["code"] == "VALIDATION_ERROR"

    for path in (
        "/explorer/payments/PAY-DOES-NOT-EXIST",
        "/explorer/evidence/0xDOESNOTEXIST",
        "/explorer/token-operations/TOP-DOES-NOT-EXIST",
        "/explorer/iso/ISO-DOES-NOT-EXIST",
    ):
        response = client.get(path, headers=_auth(auditor))
        assert response.status_code == 404, (path, response.text)

    detail = client.get(f"/explorer/payments/{payment.id}", headers=_auth(auditor))
    assert detail.status_code == 200
    assert client.get(f"/explorer/payments/{payment.id}", headers=_auth(corporate)).status_code == 403


def test_search_finds_payment_by_payment_id_transaction_reference_and_eas_uid(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-SEARCH-1", reference="EXPLORER-SEARCH-REF")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")

    for query in (payment.id, payment.transaction_id, "EXPLORER-SEARCH-REF"):
        result = _search(client, auditor, query)
        ids = {item["id"] for item in result["groups"]["payments"]}
        assert payment.id in ids, query

    detail = client.get(f"/explorer/payments/{payment.id}", headers=_auth(auditor)).json()
    uid = detail["evidence"][0]["uid"]
    result = _search(client, auditor, uid)
    assert payment.id in {item["id"] for item in result["groups"]["payments"]}
    assert uid in {item["uid"] for item in result["groups"]["attestations"]}


def test_search_finds_token_operations_accounts_issuers_and_honours_limit(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-SEARCH-2")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    operation = app.store.query_one(
        "SELECT id,external_ref FROM token_operations WHERE correlation_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (payment.correlation_id,),
    )
    assert operation is not None

    by_id = _search(client, auditor, operation["id"])
    assert operation["id"] in {item["id"] for item in by_id["groups"]["token_operations"]}
    by_ref = _search(client, auditor, operation["external_ref"])
    assert operation["id"] in {item["id"] for item in by_ref["groups"]["token_operations"]}
    by_account = _search(client, auditor, "ACC-CORP-A-EUR")
    assert "ACC-CORP-A-EUR" in {item["account_id"] for item in by_account["groups"]["accounts"]}
    by_issuer = _search(client, auditor, "LE-EUR-BC")
    assert "LE-EUR-BC" in {item["id"] for item in by_issuer["groups"]["issuers"]}
    limited = _search(client, auditor, "ACC", limit=1)
    assert all(len(items) <= 1 for items in limited["groups"].values())


def test_search_and_detail_cover_iso20022_records(funded_app):
    app = funded_app
    ingested = app.iso.ingest_pain001(ISO_FIXTURE.read_text(), "INBOUND")
    assert ingested.accepted, ingested
    assert ingested.record_id
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")

    search = _search(client, auditor, "AGORA-PAIN001")
    ids = {item["id"] for item in search["groups"]["iso_messages"]}
    assert ingested.record_id in ids
    detail = client.get(f"/explorer/iso/{ingested.record_id}", headers=_auth(auditor))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["record"]["msg_type"] == "pain.001.001.09"
    assert body["record"]["msg_id"] == "AGORA-PAIN001-0001"
    assert body["lifecycle"]["record_id"] == ingested.record_id
    assert body["record"]["payload_xml"]


def test_payment_detail_aggregates_events_evidence_tokens_and_booking(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-DETAIL-1")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    response = client.get(f"/explorer/payments/{payment.id}", headers=_auth(auditor))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["kind"] == "payment"
    assert data["summary"]["id"] == payment.id
    assert data["summary"]["transaction_id"] == payment.transaction_id
    assert data["summary"]["state"] == "SETTLED"
    assert data["summary"]["flow"] == "SAME_CURRENCY"
    assert data["compliance"]["approved"] is True
    assert len(data["events"]) >= 10
    assert len(data["evidence"]) == 5
    assert len(data["token_operations"]) == 1
    assert len(data["confirmations"]) == 2
    assert data["journals"]
    assert data["reconciliation"]["last"]["status"] == "MATCHED"
    assert data["reconciliation"]["run"]["findings"] == []
    assert data["metadata"]["business_hash"]


def test_fx_payment_detail_includes_quote_and_pvp_handle(funded_app):
    app = funded_app
    out = app.payments.submit(
        instruction(
            transaction_id="TXN-EXPLORER-FX-1",
            source_currency="EUR",
            source_amount="50000.00",
            delivery_currency="USD",
            conversion="CONVERT",
            beneficiary="CORP-B",
        ),
        "ACT-CORP-A",
    )
    assert out.payment.state.value == "AWAITING_QUOTE"
    app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    payment = _payment_for(app, out.payment.id)
    assert payment.state.value == "SETTLED"
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    response = client.get(f"/explorer/payments/{payment.id}", headers=_auth(auditor))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["summary"]["flow"] == "FX"
    assert data["quote"]["quote_id"] == out.quote.id
    assert data["quote"]["executable_rate"]
    assert data["pvp"]["handle_id"]
    assert data["pvp"]["prepare"]


def test_evidence_and_token_operation_details_link_back_to_the_payment(funded_app):
    app = funded_app
    payment = _submit(app, transaction_id="TXN-EXPLORER-EVIDENCE-1")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    payment_data = client.get(f"/explorer/payments/{payment.id}", headers=_auth(auditor)).json()
    uid = payment_data["evidence"][0]["uid"]
    evidence = client.get(f"/explorer/evidence/{uid}", headers=_auth(auditor))
    assert evidence.status_code == 200, evidence.text
    evidence_data = evidence.json()
    assert evidence_data["attestation"]["uid"] == uid
    assert evidence_data["verification"]["valid"] is True
    assert evidence_data["payment"]["id"] == payment.id

    operation = app.store.query_one(
        "SELECT id FROM token_operations WHERE correlation_id=? ORDER BY created_at DESC LIMIT 1",
        (payment.correlation_id,),
    )
    assert operation is not None
    operation_detail = client.get(f"/explorer/token-operations/{operation['id']}", headers=_auth(auditor))
    assert operation_detail.status_code == 200, operation_detail.text
    operation_data = operation_detail.json()
    assert operation_data["payment"]["id"] == payment.id
    assert operation_data["journals"]


def test_topology_simulated_mode_reports_state_without_fake_chain_metadata(funded_app, monkeypatch):
    app = funded_app
    monkeypatch.setenv("AGORA_BLOCKSCOUT_URL", "http://blockscout.invalid:4000/")
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    response = client.get("/platform/topology", headers=_auth(auditor))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["network"]["simulated"] is True
    assert data["network"]["mode"] == "simulated"
    assert data["network"]["bridge"] is None
    assert data["nodes"] == []
    assert len(data["issuers"]) == 3
    assert len(data["participants"]) == 11
    assert len(data["tokens"]) == 3
    assert all(item["token_address"] is None for item in data["issuers"])
    assert data["evidence"]["mode"] == "SIMULATED_LOCAL"
    assert data["evidence"]["deployed"] is False
    assert data["evidence"]["schema_count"] == 6
    eur = next(item for item in data["issuers"] if item["id"] == "LE-EUR-BC")
    assert eur["supply"]["formatted"] == "EUR 1,000,000.00"
    assert data["privacy"]["pente_groups"] == 0
    assert data["payments"]["total"] == 0
    assert data["block_explorer"]["base_url"] == "http://blockscout.invalid:4000"


def test_topology_surfaces_bridge_token_node_and_evidence_metadata(funded_app, monkeypatch):
    app = funded_app
    fake = {
        "adapter": "paladin-noto",
        "mode": "paladin",
        "network_id": "paladin-shared-besu",
        "atomic_pvp": True,
        "status": "degraded",
        "simulated": False,
        "health": {"status": "ok"},
        "bridge": {"status": "ok", "token_count": 3, "pvp_handles": 2, "pente_groups": 1},
        "tokens": {
            "LE-EUR-BC": {
                "issuer_id": "LE-EUR-BC",
                "address": "0xEURTOKEN",
                "name": "Agora EUR deposit",
                "symbol": "AG-EUR",
                "supply": 12345,
                "notary_identity": "eurNotary@node1",
                "simulated": False,
            }
        },
        "chain_nodes": [
            {"name": "node1", "status": "ok", "block_number": 42, "chain_id": 1337},
            {"name": "node2", "status": "unavailable", "error": "connection refused"},
        ],
        "eas": {
            "deployed": True,
            "eas": "0xEAS",
            "schema_registry": "0xSCHEMA",
            "schema_uids": {},
        },
        "pente_groups": 1,
        "errors": [],
    }
    monkeypatch.setattr(app.tokens, "describe_network", lambda: fake)
    client = _client(app)
    auditor = app.issue_token("ACT-AUDITOR")
    response = client.get("/platform/topology", headers=_auth(auditor))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["network"]["mode"] == "paladin"
    assert data["network"]["simulated"] is False
    assert data["network"]["bridge"]["status"] == "ok"
    nodes = {node["id"]: node for node in data["nodes"]}
    assert nodes["node1"]["status"] == "ok"
    assert nodes["node1"]["block_number"] == 42
    assert nodes["node1"]["notaries"] == ["LE-EUR-BC"]
    assert nodes["node2"]["status"] == "unavailable"
    eur = next(item for item in data["issuers"] if item["id"] == "LE-EUR-BC")
    assert eur["token_address"] == "0xEURTOKEN"
    assert eur["token_symbol"] == "AG-EUR"
    assert eur["supply"]["formatted"] == "EUR 123.45"
    assert data["evidence"]["eas_address"] == "0xEAS"
    assert data["evidence"]["schema_registry"] == "0xSCHEMA"
    assert data["evidence"]["deployed"] is True
