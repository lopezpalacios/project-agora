from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from agora.errors import PermissionDenied, ValidationError
from agora.ids import utcnow
from agora.money import Currency, quantize_minor
from agora.oracle import FX_DATASET, MARKET_DATASET, NAV_DATASET, OracleService
from agora.store import Store


def test_oracle_observations_are_signed_and_verified(app):
    obs = app.oracle.latest(FX_DATASET, "EUR/USD")
    assert obs is not None
    observation, age = obs
    assert age >= 0
    assert app.oracle.verify_signature(observation) is True
    tampered = observation.model_copy(update={"value": observation.value + Decimal("0.1000")})
    assert app.oracle.verify_signature(tampered) is False


def test_reference_rates_market_data_and_nav_are_distinct_datasets(app):
    reference = app.oracle.get_reference_rate("EUR", "USD")
    assert reference["rate"] == Decimal("1.0815")
    assert reference["source_observation"] == "EUR/USD"
    assert {o.instrument for o in app.oracle.dataset(MARKET_DATASET)} == {
        "SPX",
        "NDX",
        "SPY",
        "VOO",
        "QQQ",
    }
    assert app.oracle.dataset(NAV_DATASET)[0].instrument == "FUND-AGORA-MMF-001"
    # A missing direct pair can be derived by inversion, and is labelled as such.
    derived = app.oracle.get_reference_rate("USD", "EUR")
    assert derived["derived_inverse"] is True
    assert "USD/EUR" not in app.config.oracle.reference_rates


def test_outlier_observation_is_rejected(app):
    with pytest.raises(ValidationError, match="outlier"):
        app.oracle.publish(
            dataset=FX_DATASET,
            instrument="EUR/USD",
            value="3.0000",
            unit="quote_per_base",
            source="synthetic-test",
            provenance="unit test synthetic",
            kind="FX_REFERENCE",
        )
    values = [o.value for o in app.oracle.dataset(FX_DATASET) if o.instrument == "EUR/USD"]
    assert values[-1] == Decimal("1.0815")


def test_fx_quote_is_executable_and_priced_from_reference(app):
    quote = app.fx.request_quote(
        base_currency=Currency.EUR,
        quote_currency=Currency.USD,
        corporate_id="CORP-A",
        requested_by="ACT-CORP-A",
    )
    reference = Decimal("1.0815")
    assert quote.reference_rate == reference
    assert quote.rate < reference
    assert quote.fee_bps == Decimal("5")
    assert quote.expires_at > quote.issued_at
    assert quote.source == "agora-synthetic-fx-lp"
    source_minor = 10_000_000
    expected = (
        quantize_minor(Decimal(source_minor) / Decimal("100") * quote.rate, "USD") - quote.fixed_fee_minor
    )
    assert app.fx.destination_amount(quote, source_minor) == expected
    assert app.fx.fee_amount(quote, source_minor) > 0


def test_fx_quote_acceptance_is_actor_and_corporate_bound(app):
    quote = app.fx.request_quote(
        base_currency=Currency.EUR,
        quote_currency=Currency.USD,
        corporate_id="CORP-A",
        requested_by="ACT-CORP-A",
    )
    with pytest.raises(PermissionDenied):
        app.fx.accept_quote(quote.id, "ACT-CORP-B")
    with pytest.raises(PermissionDenied):
        app.fx.request_quote(
            base_currency=Currency.EUR,
            quote_currency=Currency.USD,
            corporate_id="CORP-B",
            requested_by="ACT-CORP-A",
        )
    accepted = app.fx.accept_quote(quote.id, "ACT-CORP-A")
    assert accepted.status.value == "ACCEPTED"


def test_stale_reference_rate_is_refreshed_by_fallback_policy(app):
    # Move the stored EUR/USD reference observation outside the freshness and
    # signature validity window, then ask for a quote. FXService must call the
    # explicit synthetic fallback and re-sign a fresh observation.
    row = app.store.query_one(
        "SELECT id,payload_json FROM oracle_observations WHERE dataset=? AND instrument='EUR/USD' "
        "ORDER BY observed_at DESC LIMIT 1",
        (FX_DATASET,),
    )
    assert row
    import json

    payload = json.loads(row["payload_json"])
    payload["observed_at"] = "2020-01-01T00:00:00Z"
    app.store.execute(
        "UPDATE oracle_observations SET observed_at=?,payload_json=? WHERE id=?",
        ("2020-01-01T00:00:00Z", json.dumps(payload), row["id"]),
    )
    quote = app.fx.request_quote(
        base_currency=Currency.EUR,
        quote_currency=Currency.USD,
        corporate_id="CORP-A",
        requested_by="ACT-CORP-A",
    )
    assert quote.reference_rate == Decimal("1.0815")
    assert quote.status.value == "ACTIVE"


def test_oracle_service_rejects_future_timestamps(tmp_path):
    store = Store(tmp_path / "oracle.db")
    from agora.config import load_config

    config = load_config()
    oracle = OracleService(store, config)
    with pytest.raises(ValidationError, match="future"):
        oracle.publish(
            dataset=FX_DATASET,
            instrument="EUR/USD",
            value="1.08",
            unit="quote_per_base",
            source="test",
            provenance="synthetic",
            kind="FX_REFERENCE",
            observed_at=utcnow() + timedelta(minutes=5),
        )
    store.close()
