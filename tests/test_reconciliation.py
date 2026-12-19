from __future__ import annotations

import json

import pytest

from agora.errors import PermissionDenied
from agora.ids import new_id
from agora.models import PaymentState
from tests.conftest import instruction


def _checks(run: dict) -> set[str]:
    return {f["check"] for f in run["findings"]}


def _same_currency_payment(app, txid: str = "TXN-RECON-1"):
    out = app.payments.submit(instruction(transaction_id=txid), "ACT-CORP-A")
    assert out.payment.state is PaymentState.SETTLED
    return out.payment


def _fx_payment(app, txid: str = "TXN-RECON-FX"):
    out = app.payments.submit(
        instruction(
            transaction_id=txid,
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
        ),
        "ACT-CORP-A",
    )
    accepted = app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    assert accepted.payment.state is PaymentState.SETTLED
    return accepted.payment


def test_full_reconciliation_matches_after_payment(funded_app):
    app = funded_app
    _same_currency_payment(app)
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert run["status"] == "MATCHED", run["findings"]
    assert run["transaction_count"] == 1
    assert run["finding_count"] == 0


def test_reconciliation_requires_permission(funded_app):
    app = funded_app
    with pytest.raises(PermissionDenied):
        app.reconciliation.run_full("ACT-CORP-A")


def test_accounting_mismatch_is_detected(funded_app):
    app = funded_app
    _same_currency_payment(app)
    # Book a transfer with no matching token movement.
    app.ledger.record_transfer(
        payment_id="TXN-STRAY-BANK",
        correlation_id="TXN-STRAY-BANK",
        issuer_id="LE-EUR-BC",
        source_account_id="ACC-CORP-A-EUR",
        destination_account_id="ACC-CORP-D-EUR",
        amount_minor=100,
        reference="stray booking",
        transaction_id="TXN-STRAY-BANK",
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert run["status"] == "MISMATCH"
    assert "account_deposit_vs_token_position" in _checks(run)


def test_missing_booking_confirmation_is_detected(funded_app):
    app = funded_app
    payment = _same_currency_payment(app, "TXN-MISSING-CONF")
    app.store.execute(
        'DELETE FROM booking_confirmations WHERE payment_id=? AND payload_json LIKE \'%"direction":"CREDIT"%\'',
        (payment.transaction_id,),
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "missing_booking_record" in _checks(run)


def test_duplicate_token_operation_is_detected(funded_app):
    app = funded_app
    payment = _same_currency_payment(app, "TXN-DUP-TOKEN")
    row = app.store.query_one(
        "SELECT * FROM token_operations WHERE correlation_id=?", (payment.transaction_id,)
    )
    assert row is not None
    app.store.execute(
        "INSERT INTO token_operations(id,correlation_id,legal_issuer_id,operation,source_account_id,"
        "destination_account_id,amount_minor,adapter,external_ref,status,metadata_json,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "TOP-" + new_id("X"),
            row["correlation_id"],
            row["legal_issuer_id"],
            row["operation"],
            row["source_account_id"],
            row["destination_account_id"],
            row["amount_minor"],
            row["adapter"],
            "SIMULATED-DUP",
            row["status"],
            "{}",
            row["created_at"],
        ),
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "duplicate_token_operation" in _checks(run)


def test_partial_fx_settlement_is_detected(funded_app):
    app = funded_app
    payment = _fx_payment(app, "TXN-PARTIAL-FX")
    journals = app.ledger.journals(payment.transaction_id)
    assert len(journals) == 2
    remove = journals[1]
    app.store.execute("DELETE FROM bank_journals WHERE id=?", (remove["id"],))
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "partial_fx_settlement" in _checks(run)


def test_incorrect_amount_is_detected(funded_app):
    app = funded_app
    payment = _same_currency_payment(app, "TXN-WRONG-AMOUNT")
    journal = app.ledger.journals(payment.transaction_id)[0]
    app.store.execute(
        "UPDATE bank_journals SET amount_minor=? WHERE id=?",
        (journal["amount_minor"] + 1, journal["id"]),
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "incorrect_amount_or_leg" in _checks(run)


def test_rejected_transaction_moves_no_funds(funded_app):
    app = funded_app
    app.compliance.block_party(
        "ACT-EUR-OPS", subject_type="participant", subject_id="CORP-D", reason="test reject"
    )
    out = app.payments.submit(instruction(transaction_id="TXN-REJECTED"), "ACT-CORP-A")
    assert out.payment.state is PaymentState.REJECTED
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "rejected_transaction_moved_funds" not in _checks(run)
    assert run["status"] == "MATCHED"


def test_unmatched_token_operation_is_detected(funded_app):
    app = funded_app
    app.tokens.transfer(
        "LE-EUR-BC",
        "ACC-CORP-A-EUR",
        "ACC-CORP-D-EUR",
        100,
        "TXN-STRAY-TOKEN",
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "unmatched_token_operation" in _checks(run)


def test_supply_mismatch_is_detected(funded_app):
    app = funded_app
    app.store.execute(
        "UPDATE token_supplies SET supply_minor=supply_minor+1 WHERE legal_issuer_id='LE-EUR-BC'"
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "noto_supply_vs_bank_liability" in _checks(run)


def test_delayed_confirmation_is_flagged(funded_app):
    app = funded_app
    issuer = app.store.get_legal_issuer("LE-EUR-BC")
    app.store.save_legal_issuer(issuer.model_copy(update={"auto_finality": False}))
    out = app.payments.submit(instruction(transaction_id="TXN-DELAYED"), "ACT-CORP-A")
    assert out.payment.state is PaymentState.BOOKED
    app.reconciliation.delayed_after_seconds = 0
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "delayed_confirmation" in _checks(run)


def test_revoked_evidence_invalidates_reconciliation(funded_app):
    app = funded_app
    payment = _same_currency_payment(app, "TXN-REVOKED-EVIDENCE")
    compliance_uid = next(
        e["uid"]
        for e in payment.metadata["evidence_chain"]
        if e["schema"] == "originating_compliance_approval"
    )
    app.evidence.revoke(compliance_uid, "ACT-EUR-OPS")
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "invalid_or_revoked_evidence" in _checks(run)


def test_iso_lifecycle_failure_is_a_reconciliation_finding(funded_app):
    app = funded_app
    payment = _same_currency_payment(app, "TXN-ISO-FAIL")
    app.store.execute(
        "INSERT INTO iso_messages(id,transaction_id,msg_id,msg_type,direction,status,payload_xml,"
        "validation_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (
            new_id("ISO"),
            payment.transaction_id,
            "MSG-FAIL",
            "pacs.008.001.08",
            "OUTBOUND",
            "REJECTED",
            "<synthetic/>",
            json.dumps({"valid": False}),
            "2026-12-19T00:00:00Z",
        ),
    )
    run = app.reconciliation.run_full("ACT-AUDITOR")
    assert "iso20022_lifecycle" in _checks(run)
