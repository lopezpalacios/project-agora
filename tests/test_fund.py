from __future__ import annotations

import pytest

from agora.errors import InsufficientBalance, NotFoundError, PermissionDenied, ValidationError
from tests.conftest import issue


def _funded(app):
    issue(app, "ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 200_000_00, "fund test")
    return app


def test_fund_nav_is_signed_and_distinguishes_units(app):
    nav = app.fund.nav("FUND-AGORA-MMF-001")
    assert nav["currency"] == "EUR"
    assert nav["nav"] == "1.0000"
    assert nav["kind"] == "SYNTHETIC_FUND_NAV"
    assert nav["signature"]
    assert nav["source"] == "synthetic-config"
    with pytest.raises(NotFoundError):
        app.fund.nav("UNKNOWN-FUND")


def test_subscription_and_redemption_update_units_and_cash(app):
    _funded(app)
    sub = app.fund.subscribe(
        actor_id="ACT-CORP-A",
        fund_id="FUND-AGORA-MMF-001",
        cash_account_id="ACC-CORP-A-EUR",
        amount_minor=10_000_00,
        idempotency_key="fund-sub-1",
    )
    assert sub["status"] == "COMPLETED"
    assert sub["units"] == "10000.000000"
    assert app.tokens.available_balance("ACC-CORP-A-EUR") == 190_000_00
    assert app.tokens.available_balance("ACC-FUND-AM-EUR") == 10_000_00
    assert app.fund.positions("CORP-A")[0]["units"] == "10000.000000"
    assert app.fund.unit_reconciliation("FUND-AGORA-MMF-001")["matched"] is True
    replay = app.fund.subscribe(
        actor_id="ACT-CORP-A",
        fund_id="FUND-AGORA-MMF-001",
        cash_account_id="ACC-CORP-A-EUR",
        amount_minor=10_000_00,
        idempotency_key="fund-sub-1",
    )
    assert replay["idempotent_replay"] is True
    assert replay["transaction_id"] == sub["transaction_id"]
    assert app.fund.positions("CORP-A")[0]["units"] == "10000.000000"

    red = app.fund.redeem(
        actor_id="ACT-CORP-A",
        fund_id="FUND-AGORA-MMF-001",
        cash_account_id="ACC-CORP-A-EUR",
        units="4000.000000",
        idempotency_key="fund-red-1",
    )
    assert red["status"] == "COMPLETED"
    assert red["cash_amount_minor"] == 4_000_00
    assert app.fund.positions("CORP-A")[0]["units"] == "6000.000000"
    assert app.tokens.available_balance("ACC-FUND-AM-EUR") == 6_000_00
    assert app.fund.unit_reconciliation("FUND-AGORA-MMF-001")["matched"] is True


def test_redemption_cannot_exceed_investor_units(app):
    _funded(app)
    with pytest.raises(InsufficientBalance):
        app.fund.redeem(
            actor_id="ACT-CORP-A",
            fund_id="FUND-AGORA-MMF-001",
            cash_account_id="ACC-CORP-A-EUR",
            units="1.000000",
        )
    assert app.fund.positions("CORP-A") == []


def test_subscription_is_denominated_in_fund_currency(app):
    _funded(app)
    issue(app, "ACT-USD-OPS", "LE-USD-BC", "ACC-CORP-A-USD", 1_000_00, "usd")
    with pytest.raises(ValidationError, match="base currency"):
        app.fund.subscribe(
            actor_id="ACT-CORP-A",
            fund_id="FUND-AGORA-MMF-001",
            cash_account_id="ACC-CORP-A-USD",
            amount_minor=100_00,
        )


def test_fund_requires_subscribe_permission_and_own_cash_account(app):
    _funded(app)
    with pytest.raises(PermissionDenied):
        app.fund.subscribe(
            actor_id="ACT-EUR-OPS",
            fund_id="FUND-AGORA-MMF-001",
            cash_account_id="ACC-CORP-A-EUR",
            amount_minor=100_00,
        )
    with pytest.raises(ValidationError):
        app.fund.subscribe(
            actor_id="ACT-CORP-B",
            fund_id="FUND-AGORA-MMF-001",
            cash_account_id="ACC-CORP-A-EUR",
            amount_minor=100_00,
        )


def test_fund_units_are_not_bank_deposit_tokens(app):
    _funded(app)
    before_supply = app.tokens.supply("LE-EUR-BC")
    before_deposit = app.ledger.total_deposit_liability("LE-EUR-BC")
    app.fund.subscribe(
        actor_id="ACT-CORP-A",
        fund_id="FUND-AGORA-MMF-001",
        cash_account_id="ACC-CORP-A-EUR",
        amount_minor=10_000_00,
    )
    # The total deposit liability and Noto supply are unchanged: only ownership moved
    # to the fund's deposit account. Units are a separate fund liability.
    assert app.tokens.supply("LE-EUR-BC") == before_supply
    assert app.ledger.total_deposit_liability("LE-EUR-BC") == before_deposit
    assert app.fund.positions("CORP-A")[0]["units"] == "10000.000000"
