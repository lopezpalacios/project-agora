from __future__ import annotations

from datetime import timedelta

import pytest

from agora.errors import (
    ConflictError,
    InsufficientBalance,
    PermissionDenied,
    QuoteExpired,
    TokenAdapterError,
    ValidationError,
)
from agora.ids import utcnow
from agora.models import PaymentFlow, PaymentState
from tests.conftest import instruction


def test_same_currency_payment_flows_from_token_to_bank_finality(funded_app):
    app = funded_app
    out = app.payments.submit(instruction(), "ACT-CORP-A", idempotency_key="same-currency-1")
    payment = out.payment
    assert payment.state is PaymentState.SETTLED
    assert payment.flow is PaymentFlow.SAME_CURRENCY
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 900_000_00
    assert app.tokens.available_balance("ACC-CORP-D-EUR") == 100_000_00
    assert app.ledger.deposit_balance("ACC-CORP-D-EUR") == 100_000_00
    events = [e["event_type"] for e in app.store.payment_events(payment.id)]
    assert events.index("payment.token_confirmed") < events.index("payment.booked")
    assert events.index("payment.booked") < events.index("payment.settled")
    confirmations = app.store.get_confirmations(payment.transaction_id)
    assert len(confirmations) == 2
    assert {c.settlement_status for c in confirmations} == {"FINAL"}
    assert all(c.evidence_reference for c in confirmations)
    chain = payment.metadata["evidence_chain"]
    assert [e["schema"] for e in chain] == [
        "payment_instruction_validation",
        "beneficiary_eligibility",
        "originating_compliance_approval",
        "booking_centre_settlement_confirmation",
        "final_payment_evidence",
    ]
    for item in chain:
        assert item["mode"] == "SIMULATED_LOCAL"
        if item["previous_uid"]:
            assert item["previous_uid"] in {e["uid"] for e in chain[: chain.index(item)]}
    # The final reconciliation should see matched accounting.
    run = app.reconciliation.get_run(payment.metadata["last_reconciliation"]["run_id"])
    assert run["status"] == "MATCHED", run["findings"]


def test_cross_booking_centre_same_currency_keeps_eur_issuer_liability(funded_app):
    app = funded_app
    usd_supply_before = app.tokens.supply("LE-USD-BC")
    out = app.payments.submit(instruction(originator="CORP-A", beneficiary="CORP-B"), "ACT-CORP-A")
    payment = out.payment
    assert payment.state is PaymentState.SETTLED
    assert payment.flow is PaymentFlow.CROSS_BOOKING_CENTRE_SAME_CURRENCY
    # B has a USD primary relationship, but receives an EUR claim against LE-EUR-BC.
    assert app.tokens.available_balance("ACC-CORP-B-EUR") == 100_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == 1_000_000_00
    assert app.tokens.supply("LE-USD-BC") == usd_supply_before
    assert app.tokens.supply("LE-EUR-BC") == 1_000_000_00
    confirmations = app.store.get_confirmations(payment.transaction_id)
    assert {c.legal_issuer_id for c in confirmations} == {"LE-EUR-BC"}


def test_corporate_usd_and_chf_payments(funded_app):
    app = funded_app
    usd = app.payments.submit(
        instruction(
            originator="CORP-B",
            beneficiary="CORP-C",
            source_currency="USD",
            delivery_currency="USD",
        ),
        "ACT-CORP-B",
    )
    assert usd.payment.state is PaymentState.SETTLED
    assert app.tokens.available_balance("ACC-CORP-C-USD") == 100_000_00

    chf = app.payments.submit(
        instruction(
            originator="CORP-C",
            beneficiary="CORP-B",
            source_currency="CHF",
            delivery_currency="CHF",
        ),
        "ACT-CORP-C",
    )
    assert chf.payment.state is PaymentState.SETTLED
    assert app.tokens.available_balance("ACC-CORP-B-CHF") == 100_000_00


def test_invalid_beneficiary_has_no_deposit_account(funded_app):
    app = funded_app
    with pytest.raises(ValidationError, match="beneficiary"):
        app.payments.submit(
            instruction(beneficiary="CORP-X", transaction_id="TXN-INVALID-BEN"),
            "ACT-CORP-A",
        )
    assert app.store.get_payment_by_transaction_id("TXN-INVALID-BEN") is None


def test_insufficient_balance_is_rejected_before_transfer(funded_app):
    app = funded_app
    out = app.payments.submit(instruction(source_amount="2000000.00"), "ACT-CORP-A")
    assert out.payment.state is PaymentState.REJECTED
    assert "insufficient" in (out.payment.rejection_reason or "")
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000_000_00
    assert app.tokens.available_balance("ACC-CORP-D-EUR") == 0
    assert not app.store.query_all(
        "SELECT 1 FROM token_operations WHERE correlation_id=?", (out.payment.transaction_id,)
    )


def test_duplicate_payment_does_not_move_funds_twice(funded_app):
    app = funded_app
    req = instruction(transaction_id="TXN-DUPLICATE-1")
    first = app.payments.submit(req, "ACT-CORP-A")
    second = app.payments.submit(req, "ACT-CORP-A")
    assert first.payment.id == second.payment.id
    assert second.replayed is True
    assert app.tokens.available_balance("ACC-CORP-D-EUR") == 100_000_00
    assert len(app.store.get_confirmations("TXN-DUPLICATE-1")) == 2

    with pytest.raises(ConflictError):
        app.payments.submit(instruction(transaction_id="TXN-DUPLICATE-1", source_amount="1.00"), "ACT-CORP-A")


def test_idempotency_key_conflict_is_rejected(funded_app):
    app = funded_app
    app.payments.submit(instruction(), "ACT-CORP-A", idempotency_key="idem-conflict")
    with pytest.raises(ConflictError):
        app.payments.submit(instruction(source_amount="2.00"), "ACT-CORP-A", idempotency_key="idem-conflict")


def test_agent_cannot_initiate_for_another_corporate(funded_app):
    app = funded_app
    with pytest.raises(PermissionDenied):
        app.payments.submit(instruction(), "ACT-CORP-B")


def test_compliance_rejection_is_auditable_and_does_not_move_funds(funded_app):
    app = funded_app
    app.compliance.block_party(
        "ACT-EUR-OPS",
        subject_type="participant",
        subject_id="CORP-D",
        reason="synthetic screening hit",
    )
    out = app.payments.submit(instruction(), "ACT-CORP-A")
    assert out.payment.state is PaymentState.REJECTED
    assert "deny-list" in (out.payment.rejection_reason or "")
    assert out.payment.metadata["compliance"]["approved"] is False
    assert app.tokens.available_balance("ACC-CORP-D-EUR") == 0
    assert app.ledger.deposit_balance("ACC-CORP-A-EUR") == 1_000_000_00


def _manual_finality_issuer(app, issuer_id: str, auto: bool = False) -> None:
    issuer = app.store.get_legal_issuer(issuer_id)
    assert issuer is not None
    app.store.save_legal_issuer(issuer.model_copy(update={"auto_finality": auto}))


def test_payment_is_not_settled_by_token_confirmation_alone(funded_app):
    app = funded_app
    _manual_finality_issuer(app, "LE-EUR-BC")
    out = app.payments.submit(instruction(), "ACT-CORP-A")
    payment = out.payment
    assert payment.state is PaymentState.BOOKED
    assert payment.state is not PaymentState.SETTLED
    assert "final_payment_evidence" not in [e["schema"] for e in payment.metadata["evidence_chain"]]
    assert {c.settlement_status for c in app.store.get_confirmations(payment.transaction_id)} == {"BOOKED"}
    assert app.tokens.available_balance("ACC-CORP-D-EUR") == 100_000_00

    with pytest.raises(PermissionDenied):
        app.payments.finalize_payment(payment.id, "LE-EUR-BC", "ACT-CORP-A")
    with pytest.raises(ValidationError):
        app.payments.finalize_payment(payment.id, "LE-USD-BC", "ACT-USD-OPS")

    finalized = app.payments.finalize_payment(payment.id, "LE-EUR-BC", "ACT-EUR-OPS")
    assert finalized.payment.state is PaymentState.SETTLED
    assert {c.settlement_status for c in app.store.get_confirmations(payment.transaction_id)} == {"FINAL"}
    assert "final_payment_evidence" in [e["schema"] for e in finalized.payment.metadata["evidence_chain"]]


def test_fx_eur_usd_atomic_pvp(funded_app):
    app = funded_app
    eur_supply_before = app.tokens.supply("LE-EUR-BC")
    out = app.payments.submit(
        instruction(
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
        ),
        "ACT-CORP-A",
    )
    assert out.payment.state is PaymentState.AWAITING_QUOTE
    assert out.quote is not None
    assert out.quote.base_currency.value == "EUR"
    assert out.quote.reference_rate is not None
    assert out.quote.rate < out.quote.reference_rate
    idle_balance = app.tokens.available_balance("ACC-CORP-A-EUR")
    assert idle_balance == 1_000_000_00

    accepted = app.payments.accept_quote(
        out.payment.id, out.quote.id, "ACT-CORP-A", idempotency_key="fx-accept"
    )
    payment = accepted.payment
    assert payment.state is PaymentState.SETTLED
    assert payment.flow is PaymentFlow.FX
    assert payment.delivery_amount_minor and payment.delivery_amount_minor > 0
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 900_000_00
    assert app.tokens.available_balance("ACC-FX-LP-EUR") == 100_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == (1_000_000_00 + payment.delivery_amount_minor)
    assert app.tokens.supply("LE-EUR-BC") == eur_supply_before
    assert app.tokens.supply("LE-USD-BC") > 1_000_000_00
    assert app.tokens.locked_balance("ACC-CORP-A-EUR") == 0
    assert app.tokens.locked_balance("ACC-FX-LP-USD") == 0
    operations = app.store.query_all(
        "SELECT * FROM token_operations WHERE correlation_id=?", (payment.transaction_id,)
    )
    assert len(operations) == 2
    assert all('"pvp_handle"' in row["metadata_json"] for row in operations)
    assert len(app.store.get_confirmations(payment.transaction_id)) == 4
    assert {c.settlement_status for c in app.store.get_confirmations(payment.transaction_id)} == {"FINAL"}
    assert "fx_quote_acceptance" in [e["schema"] for e in payment.metadata["evidence_chain"]]
    replay = app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    assert replay.replayed is True
    assert app.tokens.available_balance("ACC-CORP-B-USD") == (1_000_000_00 + payment.delivery_amount_minor)


def test_fx_usd_chf_atomic_pvp(funded_app):
    app = funded_app
    out = app.payments.submit(
        instruction(
            originator="CORP-B",
            beneficiary="CORP-C",
            source_currency="USD",
            delivery_currency="CHF",
            conversion="CONVERT",
        ),
        "ACT-CORP-B",
    )
    assert out.payment.state is PaymentState.AWAITING_QUOTE
    accepted = app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-B")
    payment = accepted.payment
    assert payment.state is PaymentState.SETTLED
    assert app.tokens.available_balance("ACC-FX-LP-CHF") < 500_000_00
    assert app.tokens.available_balance("ACC-CORP-C-CHF") == (1_000_000_00 + payment.delivery_amount_minor)


def test_fx_delivery_amount_mismatch_is_rejected(funded_app):
    app = funded_app
    out = app.payments.submit(
        instruction(
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
            delivery_amount="1.00",
        ),
        "ACT-CORP-A",
    )
    with pytest.raises(ValidationError):
        app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    payment = app.payments.get_payment(out.payment.id)
    assert payment.state is PaymentState.REJECTED
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == 1_000_000_00


def test_expired_fx_quote_is_rejected_without_moving_funds(funded_app):
    app = funded_app
    out = app.payments.submit(
        instruction(
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
        ),
        "ACT-CORP-A",
    )
    quote = app.store.get_quote(out.quote.id)
    assert quote is not None
    quote.expires_at = utcnow() - timedelta(seconds=1)
    app.store.save_quote(quote)
    with pytest.raises(QuoteExpired):
        app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    payment = app.payments.get_payment(out.payment.id)
    assert payment.state is PaymentState.REJECTED
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == 1_000_000_00


def test_fx_failure_has_no_one_sided_finality(funded_app, monkeypatch):
    app = funded_app
    out = app.payments.submit(
        instruction(
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
        ),
        "ACT-CORP-A",
    )

    def failing_commit(handle_id: str):
        raise TokenAdapterError("simulated transport failure during atomic commit")

    monkeypatch.setattr(app.tokens, "commit_pvp", failing_commit)
    with pytest.raises(TokenAdapterError):
        app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    payment = app.payments.get_payment(out.payment.id)
    assert payment.state is PaymentState.FAILED
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == 1_000_000_00
    assert app.tokens.locked_balance("ACC-CORP-A-EUR") == 0
    assert app.store.get_confirmations(payment.transaction_id) == []
    assert payment.metadata.get("pvp_abort", {}).get("aborted") is True


def test_fx_insufficient_liquidity_leaves_source_untouched(funded_app):
    app = funded_app
    # Reduce the LP USD balance to zero by redeeming everything.
    app.deposits.redeem(
        actor_id="ACT-USD-OPS",
        issuer_id="LE-USD-BC",
        account_id="ACC-FX-LP-USD",
        amount_minor=500_000_00,
        reference="drain LP",
    )
    out = app.payments.submit(
        instruction(
            originator="CORP-A",
            beneficiary="CORP-B",
            source_currency="EUR",
            delivery_currency="USD",
            conversion="CONVERT",
        ),
        "ACT-CORP-A",
    )
    result = app.payments.accept_quote(out.payment.id, out.quote.id, "ACT-CORP-A")
    assert result.payment.state is PaymentState.REJECTED
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000_000_00
    assert app.tokens.available_balance("ACC-CORP-B-USD") == 1_000_000_00
    assert app.store.get_confirmations(result.payment.transaction_id) == []


def test_redemption_insufficient_balance_is_rejected(funded_app):
    app = funded_app
    with pytest.raises(InsufficientBalance):
        app.deposits.redeem(
            actor_id="ACT-EUR-OPS",
            issuer_id="LE-EUR-BC",
            account_id="ACC-CORP-D-EUR",
            amount_minor=1,
            reference="none",
        )
