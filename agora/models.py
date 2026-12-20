"""Domain models for Project Agora.

These models describe the synthetic banking control plane. They do not imply that a
legal deposit claim, banking booking, or interbank settlement has occurred outside the
test environment.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from agora.ids import new_id, utcnow
from agora.money import Currency


class ParticipantType(StrEnum):
    BOOKING_CENTRE = "booking_centre"
    CORPORATE = "corporate"
    FX_LIQUIDITY_PROVIDER = "fx_liquidity_provider"
    ASSET_MANAGER = "asset_manager"
    ORACLE = "oracle"
    AUDITOR = "auditor"


class ParticipantStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    CLOSED = "CLOSED"


class Participant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    type: ParticipantType
    legal_entity_id: str
    primary_booking_centre: str | None = None
    permitted_currencies: list[Currency]
    status: ParticipantStatus = ParticipantStatus.ACTIVE


class LegalIssuerStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    CLOSED = "CLOSED"


class LegalIssuer(BaseModel):
    """Configurable register of a currency deposit liability's legal issuer."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    currency: Currency
    booking_centre_id: str
    noto_deployment_id: str
    notary_identity: str
    deposit_liability_ledger_ref: str
    issuance_permissions: list[str] = Field(default_factory=list)
    redemption_permissions: list[str] = Field(default_factory=list)
    permitted_holder_ids: list[str] = Field(default_factory=list)
    transfer_rules: dict[str, Any] = Field(default_factory=dict)
    transaction_limit_minor: int | None = None
    auto_finality: bool = True
    status: LegalIssuerStatus = LegalIssuerStatus.ACTIVE


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    CLOSED = "CLOSED"


class Account(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str
    participant_id: str
    legal_issuer_id: str
    currency: Currency
    status: AccountStatus = AccountStatus.ACTIVE
    token_address: str | None = None
    opened_at: datetime = Field(default_factory=utcnow)


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    participant_id: str
    roles: list[str]
    status: str = "ACTIVE"


class ConversionPreference(StrEnum):
    ORIGINAL_CURRENCY = "ORIGINAL_CURRENCY"
    CONVERT = "CONVERT"


class PaymentFlow(StrEnum):
    SAME_CURRENCY = "SAME_CURRENCY"
    CROSS_BOOKING_CENTRE_SAME_CURRENCY = "CROSS_BOOKING_CENTRE_SAME_CURRENCY"
    FX = "FX"


class PaymentState(StrEnum):
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    COMPLIANCE_APPROVED = "COMPLIANCE_APPROVED"
    AWAITING_QUOTE = "AWAITING_QUOTE"
    QUOTE_ACCEPTED = "QUOTE_ACCEPTED"
    EVIDENCE_ATTESTED = "EVIDENCE_ATTESTED"
    READY = "READY"
    RESERVED = "RESERVED"
    TOKEN_CONFIRMED = "TOKEN_CONFIRMED"
    BOOKED = "BOOKED"
    SETTLED = "SETTLED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PaymentInstruction(BaseModel):
    """Client payment instruction. Required fields mirror the Project Agora mandate."""

    model_config = ConfigDict(extra="forbid")

    transaction_id: str | None = None
    originating_corporate: str
    originating_legal_entity: str
    source_currency: Currency
    source_amount: Decimal
    beneficiary_corporate: str
    beneficiary_legal_entity: str
    delivery_currency: Currency
    delivery_amount: Decimal | None = None
    conversion_preference: ConversionPreference
    payment_reference: str = Field(min_length=1, max_length=140)
    authorisation_details: dict[str, Any] = Field(default_factory=dict)
    source_account_id: str | None = None
    beneficiary_account_id: str | None = None

    @field_validator("source_amount", "delivery_amount")
    @classmethod
    def _positive_decimal(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if value <= 0:
            raise ValueError("amount must be greater than zero")
        if value.as_tuple().exponent < -2:
            raise ValueError("amount supports at most 2 decimal places")
        return value

    @model_validator(mode="after")
    def _validate_conversion(self) -> PaymentInstruction:
        if self.conversion_preference is ConversionPreference.ORIGINAL_CURRENCY:
            if self.delivery_currency != self.source_currency:
                raise ValueError("ORIGINAL_CURRENCY requires delivery_currency to equal source_currency")
        else:
            if self.delivery_currency == self.source_currency:
                raise ValueError("CONVERT requires source_currency and delivery_currency to differ")
        if not self.payment_reference.strip():
            raise ValueError("payment_reference cannot be blank")
        if not self.originating_corporate or not self.beneficiary_corporate:
            raise ValueError("corporate parties are required")
        if not self.originating_legal_entity or not self.beneficiary_legal_entity:
            raise ValueError("legal entity identifiers are required")
        return self


class PaymentRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: new_id("PAY"))
    transaction_id: str
    correlation_id: str
    flow: PaymentFlow
    state: PaymentState
    instruction: PaymentInstruction
    source_account_id: str
    beneficiary_account_id: str
    source_legal_issuer_id: str
    delivery_legal_issuer_id: str
    source_amount_minor: int
    delivery_amount_minor: int | None = None
    quote_id: str | None = None
    fx_counterparty_id: str | None = None
    fx_counterparty_source_account_id: str | None = None
    fx_counterparty_delivery_account_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    rejection_reason: str | None = None
    idempotency_key: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class PaymentStateEvent(BaseModel):
    payment_id: str
    event_type: str
    state: PaymentState
    details: dict[str, Any]
    created_at: datetime = Field(default_factory=utcnow)


class QuoteStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class FXQuote(BaseModel):
    id: str = Field(default_factory=lambda: new_id("FXQ"))
    base_currency: Currency
    quote_currency: Currency
    rate: Decimal
    reference_rate: Decimal | None = None
    reference_observed_at: datetime | None = None
    fee_bps: Decimal = Decimal("0")
    fixed_fee_minor: int = 0
    corporate_id: str | None = None
    liquidity_provider_id: str
    source: str
    issued_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime
    status: QuoteStatus = QuoteStatus.ACTIVE
    requested_by: str
    transaction_id: str | None = None

    @field_validator("rate")
    @classmethod
    def _positive_rate(cls, value: Decimal) -> Decimal:
        if value <= 0:
            raise ValueError("FX rate must be positive")
        return value

    @property
    def pair(self) -> str:
        return f"{self.base_currency.value}/{self.quote_currency.value}"


class BookingStatus(StrEnum):
    BOOKED = "BOOKED"
    FINAL = "FINAL"
    REVERSED = "REVERSED"
    REJECTED = "REJECTED"


class BookingConfirmation(BaseModel):
    id: str = Field(default_factory=lambda: new_id("BKG"))
    transaction_id: str
    correlation_id: str
    leg_id: str
    booking_centre_id: str
    legal_issuer_id: str
    currency: Currency
    amount_minor: int
    direction: str = Field(pattern="^(DEBIT|CREDIT)$")
    account_code: str
    journal_id: str
    ledger_tx_hash: str
    booking_reference: str
    confirmation_timestamp: datetime = Field(default_factory=utcnow)
    settlement_status: BookingStatus = BookingStatus.BOOKED
    evidence_reference: str | None = None


class AttestationSchema(BaseModel):
    name: str
    schema_string: str
    description: str
    version: str = "1.0.0"


class AttestationRecord(BaseModel):
    uid: str
    schema_uid: str | None
    schema_name: str
    transaction_id: str | None
    instruction_hash: str | None
    issuing_entity: str
    attestor: str
    recipient: str
    policy_version: str
    data: dict[str, Any]
    issued_at: datetime = Field(default_factory=utcnow)
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    previous_uid: str | None = None
    mode: str
    tx_hash: str | None = None


class TokenOperation(BaseModel):
    id: str = Field(default_factory=lambda: new_id("TOP"))
    correlation_id: str
    legal_issuer_id: str
    operation: str
    source_account_id: str | None = None
    destination_account_id: str | None = None
    amount_minor: int
    adapter: str
    external_ref: str | None = None
    status: str
    created_at: datetime = Field(default_factory=utcnow)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TokenReceipt(BaseModel):
    external_ref: str
    status: str
    adapter: str
    operations: list[TokenOperation] = Field(default_factory=list)


class PvPHandle(BaseModel):
    id: str
    transaction_id: str
    adapter: str
    state: str = "PREPARED"
    metadata: dict[str, Any] = Field(default_factory=dict)


class FinalityPolicy(BaseModel):
    booking_centre_id: str
    legal_issuer_id: str
    auto_finality: bool
    rules: dict[str, Any] = Field(default_factory=dict)


class ReconciliationStatus(StrEnum):
    MATCHED = "MATCHED"
    MISMATCH = "MISMATCH"
    INCOMPLETE = "INCOMPLETE"


class ReconciliationFinding(BaseModel):
    id: str = Field(default_factory=lambda: new_id("REC"))
    run_id: str
    transaction_id: str | None
    check: str
    status: ReconciliationStatus
    expected: Any = None
    actual: Any = None
    detail: str


class ReconciliationRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("RUN"))
    started_at: datetime = Field(default_factory=utcnow)
    completed_at: datetime | None = None
    status: ReconciliationStatus
    transaction_count: int = 0
    finding_count: int = 0


class FundState(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class MoneyMarketFund(BaseModel):
    id: str
    name: str
    currency: Currency
    isin: str
    status: FundState = FundState.ACTIVE


class FundNav(BaseModel):
    fund_id: str
    nav: Decimal
    valuation_timestamp: datetime
    source: str
    proof: str | None = None


class FundSubscription(BaseModel):
    id: str = Field(default_factory=lambda: new_id("SUB"))
    fund_id: str
    participant_id: str
    cash_account_id: str
    cash_amount_minor: int
    nav: Decimal
    units: Decimal
    state: str
    created_at: datetime = Field(default_factory=utcnow)


class FundRedemption(BaseModel):
    id: str = Field(default_factory=lambda: new_id("RED"))
    fund_id: str
    participant_id: str
    cash_account_id: str
    units: Decimal
    nav: Decimal
    cash_amount_minor: int
    state: str
    created_at: datetime = Field(default_factory=utcnow)


class MarketObservation(BaseModel):
    dataset: str
    instrument: str
    value: Decimal
    unit: str
    source: str
    observed_at: datetime
    received_at: datetime = Field(default_factory=utcnow)
    bid: Decimal | None = None
    ask: Decimal | None = None
    kind: str = "REFERENCE"
    provenance: str
    signature: str | None = None
