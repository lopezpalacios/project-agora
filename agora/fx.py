"""Executable FX quotes, distinct from reference rates.

A quote is an expiring, synthetic liquidity-provider commitment derived from a signed
reference observation plus an explicit spread. It is not a claim of real market liquidity.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.errors import NotFoundError, PermissionDenied, QuoteExpired, ValidationError
from agora.ids import utcnow
from agora.models import Currency, FXQuote, QuoteStatus
from agora.money import quantize_minor
from agora.oracle import OracleService
from agora.store import Store


class FXService:
    def __init__(self, store: Store, config: AgoraConfig, oracle: OracleService, auth: AuthService):
        self.store = store
        self.config = config
        self.oracle = oracle
        self.auth = auth

    def _rate(self, base: Currency, quote: Currency) -> dict:
        try:
            return self.oracle.get_reference_rate(base.value, quote.value, allow_stale=False)
        except ValidationError as exc:
            if "stale" in exc.message:
                self.oracle.ensure_fresh_reference_rates()
                return self.oracle.get_reference_rate(base.value, quote.value, allow_stale=False)
            raise

    def request_quote(
        self,
        *,
        base_currency: Currency,
        quote_currency: Currency,
        corporate_id: str,
        requested_by: str,
        transaction_id: str | None = None,
        ttl_seconds: int | None = None,
    ) -> FXQuote:
        if base_currency == quote_currency:
            raise ValidationError("FX quote requires two different currencies")
        actor = self.auth.require(requested_by, "payment.initiate")
        if actor.participant_id != corporate_id:
            raise PermissionDenied("only the originating corporate may request its FX quote")
        reference = self._rate(base_currency, quote_currency)
        ttl = ttl_seconds if ttl_seconds is not None else self.config.fx.quote_ttl_seconds
        if ttl <= 0:
            raise ValidationError("quote TTL must be positive")
        fee_bps = Decimal(self.config.fx.fee_bps)
        if fee_bps < 0 or fee_bps >= 10000:
            raise ValidationError("FX fee_bps is outside the supported range")
        executable_rate = (reference["rate"] * (Decimal("1") - fee_bps / Decimal("10000"))).quantize(
            Decimal("0.00000001")
        )
        now = utcnow()
        quote = FXQuote(
            base_currency=base_currency,
            quote_currency=quote_currency,
            rate=executable_rate,
            reference_rate=reference["rate"],
            reference_observed_at=reference["observed_at"],
            fee_bps=fee_bps,
            fixed_fee_minor=self.config.fx.fixed_fee_minor,
            liquidity_provider_id=self.config.fx.liquidity_provider_id,
            source="agora-synthetic-fx-lp",
            issued_at=now,
            expires_at=now + timedelta(seconds=ttl),
            requested_by=requested_by,
            corporate_id=corporate_id,
            transaction_id=transaction_id,
        )
        quote = quote.model_copy(
            update={
                "id": quote.id,
                "status": QuoteStatus.ACTIVE,
            }
        )
        self.store.save_quote(quote)
        self.store.add_audit(
            requested_by,
            "fx.quote.request",
            quote.id,
            {
                "pair": quote.pair,
                "reference_source": reference["source"],
                "stale": reference["stale"],
                "derived_inverse": reference["derived_inverse"],
            },
        )
        return quote

    def accept_quote(self, quote_id: str, actor_id: str, *, now: datetime | None = None) -> FXQuote:
        quote = self.store.get_quote(quote_id)
        if not quote:
            raise NotFoundError(f"unknown FX quote: {quote_id}")
        actor = self.auth.require(actor_id, "payment.initiate")
        if quote.corporate_id and actor.participant_id != quote.corporate_id:
            raise PermissionDenied("only the corporate that requested the quote may accept it")
        if quote.status is QuoteStatus.ACCEPTED:
            raise ValidationError("quote has already been accepted")
        if quote.status is QuoteStatus.CANCELLED:
            raise ValidationError("quote has been cancelled")
        if quote.status is QuoteStatus.EXPIRED or (now or utcnow()) >= quote.expires_at:
            quote.status = QuoteStatus.EXPIRED
            self.store.save_quote(quote)
            raise QuoteExpired(
                "FX quote has expired",
                details={"quote_id": quote_id, "expires_at": quote.expires_at.isoformat()},
            )
        quote.status = QuoteStatus.ACCEPTED
        self.store.save_quote(quote)
        self.store.add_audit(
            actor_id, "fx.quote.accept", quote_id, {"pair": quote.pair, "rate": str(quote.rate)}
        )
        return quote

    def destination_amount(self, quote: FXQuote, source_amount_minor: int) -> int:
        if source_amount_minor <= 0:
            raise ValidationError("source amount must be positive")
        # Source and quote currencies in this PoC both use scale 2.
        converted_major = (Decimal(source_amount_minor) / Decimal("100")) * quote.rate
        converted_minor = quantize_minor(converted_major, quote.quote_currency)
        destination = converted_minor - quote.fixed_fee_minor
        if destination <= 0:
            raise ValidationError("FX quote produces a non-positive destination amount")
        return destination

    def fee_amount(self, quote: FXQuote, source_amount_minor: int) -> int:
        if quote.reference_rate is None:
            raise ValidationError("quote has no reference rate to measure the fee against")
        gross_reference = quantize_minor(
            (Decimal(source_amount_minor) / Decimal("100")) * quote.reference_rate, quote.quote_currency
        )
        return max(0, gross_reference - self.destination_amount(quote, source_amount_minor))

    def quote_view(self, quote: FXQuote, source_amount_minor: int | None = None) -> dict:
        view = quote.model_dump(mode="json")
        view["executable_rate"] = str(quote.rate)
        view["quote_id"] = quote.id
        view["fee_rate_bps"] = str(quote.fee_bps)
        if source_amount_minor is not None:
            view["source_amount_minor"] = source_amount_minor
            view["delivery_amount_minor"] = self.destination_amount(quote, source_amount_minor)
            view["fee_amount_minor"] = self.fee_amount(quote, source_amount_minor)
        view["pair"] = quote.pair
        return view

    def mark_expired(self, quote_id: str) -> None:
        quote = self.store.get_quote(quote_id)
        if quote and quote.status is QuoteStatus.ACTIVE and quote.expires_at < utcnow():
            quote.status = QuoteStatus.EXPIRED
            self.store.save_quote(quote)
