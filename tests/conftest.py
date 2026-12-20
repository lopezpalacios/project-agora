from __future__ import annotations

from decimal import Decimal

import pytest

from agora.app import AgoraApp, create_app
from agora.models import PaymentInstruction


@pytest.fixture()
def app(tmp_path) -> AgoraApp:
    application = create_app(
        db_path=tmp_path / "agora.db",
        oracle_key_path=tmp_path / "oracle_ed25519.pem",
    )
    yield application
    application.close()


def issue(app: AgoraApp, actor: str, issuer: str, account: str, amount_minor: int, ref: str) -> dict:
    return app.deposits.issue(
        actor_id=actor,
        issuer_id=issuer,
        account_id=account,
        amount_minor=amount_minor,
        reference=ref,
    )


@pytest.fixture()
def funded_app(app: AgoraApp) -> AgoraApp:
    issue(app, "ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 1_000_000_00, "fund A EUR")
    issue(app, "ACT-USD-OPS", "LE-USD-BC", "ACC-CORP-B-USD", 1_000_000_00, "fund B USD")
    issue(app, "ACT-CHF-OPS", "LE-CHF-BC", "ACC-CORP-C-CHF", 1_000_000_00, "fund C CHF")
    issue(app, "ACT-USD-OPS", "LE-USD-BC", "ACC-FX-LP-USD", 500_000_00, "LP USD liquidity")
    issue(app, "ACT-CHF-OPS", "LE-CHF-BC", "ACC-FX-LP-CHF", 500_000_00, "LP CHF liquidity")
    return app


def instruction(
    *,
    originator: str = "CORP-A",
    beneficiary: str = "CORP-D",
    source_currency: str = "EUR",
    source_amount: str = "100000.00",
    delivery_currency: str | None = None,
    conversion: str = "ORIGINAL_CURRENCY",
    delivery_amount: str | None = None,
    transaction_id: str | None = None,
    reference: str = "SYNTHETIC-PAYMENT-REF",
) -> PaymentInstruction:
    delivery_currency = delivery_currency or source_currency
    return PaymentInstruction(
        transaction_id=transaction_id,
        originating_corporate=originator,
        originating_legal_entity=f"LE-{originator}",
        source_currency=source_currency,
        source_amount=Decimal(source_amount),
        beneficiary_corporate=beneficiary,
        beneficiary_legal_entity=f"LE-{beneficiary}",
        delivery_currency=delivery_currency,
        delivery_amount=Decimal(delivery_amount) if delivery_amount else None,
        conversion_preference=conversion,
        payment_reference=reference,
    )
