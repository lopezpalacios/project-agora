from __future__ import annotations

import pytest

from agora.errors import InsufficientBalance, PermissionDenied
from tests.conftest import issue


@pytest.mark.parametrize(
    ("issuer", "actor", "account", "currency"),
    [
        ("LE-EUR-BC", "ACT-EUR-OPS", "ACC-CORP-A-EUR", "EUR"),
        ("LE-USD-BC", "ACT-USD-OPS", "ACC-CORP-B-USD", "USD"),
        ("LE-CHF-BC", "ACT-CHF-OPS", "ACC-CORP-C-CHF", "CHF"),
    ],
)
def test_currency_issuance_creates_token_and_bank_liability(app, issuer, actor, account, currency):
    result = issue(app, actor, issuer, account, 100_000, f"issue {currency}")
    assert result["status"] == "COMPLETED"
    assert result["currency"] == currency
    assert app.tokens.available_balance(account) == 100_000
    assert app.ledger.deposit_balance(account) == 100_000
    assert app.tokens.supply(issuer) == app.ledger.total_deposit_liability(issuer) == 100_000
    assert result["finality"]["all_final"] is True
    assert {c["settlement_status"] for c in result["confirmations"]} == {"FINAL"}
    assert {c["direction"] for c in result["confirmations"]} == {"DEBIT", "CREDIT"}


def test_redemption_extinguishes_deposit_and_token_supply(app):
    issue(app, "ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 50_000, "issue")
    result = app.deposits.redeem(
        actor_id="ACT-EUR-OPS",
        issuer_id="LE-EUR-BC",
        account_id="ACC-CORP-A-EUR",
        amount_minor=20_000,
        reference="redeem",
    )
    assert result["status"] == "COMPLETED"
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 30_000
    assert app.ledger.deposit_balance("ACC-CORP-A-EUR") == 30_000
    assert app.tokens.supply("LE-EUR-BC") == 30_000


def test_redemption_cannot_overdraw_either_record(app):
    with pytest.raises(InsufficientBalance):
        app.deposits.redeem(
            actor_id="ACT-EUR-OPS",
            issuer_id="LE-EUR-BC",
            account_id="ACC-CORP-A-EUR",
            amount_minor=1,
            reference="overdraw",
        )
    assert app.tokens.supply("LE-EUR-BC") == 0
    assert app.ledger.total_deposit_liability("LE-EUR-BC") == 0


def test_unauthorized_issuance_actor_is_rejected(app):
    with pytest.raises(PermissionDenied):
        app.deposits.issue(
            actor_id="ACT-USD-OPS",
            issuer_id="LE-EUR-BC",
            account_id="ACC-CORP-A-EUR",
            amount_minor=100,
            reference="unauthorized",
        )
    with pytest.raises(PermissionDenied):
        app.deposits.issue(
            actor_id="ACT-CORP-A",
            issuer_id="LE-EUR-BC",
            account_id="ACC-CORP-A-EUR",
            amount_minor=100,
            reference="unauthorized corporate",
        )
    assert app.tokens.supply("LE-EUR-BC") == 0


def test_issuance_idempotency_does_not_double_mint(app):
    first = app.deposits.issue(
        actor_id="ACT-EUR-OPS",
        issuer_id="LE-EUR-BC",
        account_id="ACC-CORP-A-EUR",
        amount_minor=1_000,
        reference="idem",
        idempotency_key="issue-idem-1",
    )
    second = app.deposits.issue(
        actor_id="ACT-EUR-OPS",
        issuer_id="LE-EUR-BC",
        account_id="ACC-CORP-A-EUR",
        amount_minor=1_000,
        reference="idem",
        idempotency_key="issue-idem-1",
    )
    assert second["idempotent_replay"] is True
    assert second["transaction_id"] == first["transaction_id"]
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 1_000


def test_manual_finality_can_hold_a_deposit_at_booked(app):
    issuer = app.store.get_legal_issuer("LE-EUR-BC")
    app.store.save_legal_issuer(issuer.model_copy(update={"auto_finality": False}))
    result = issue(app, "ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 500, "manual")
    assert result["finality"]["all_final"] is False
    assert {c["settlement_status"] for c in result["confirmations"]} == {"BOOKED"}
    final = app.deposits.finalize(
        transaction_id=result["transaction_id"], issuer_id="LE-EUR-BC", actor_id="ACT-EUR-OPS"
    )
    assert final["finality"]["all_final"] is True
