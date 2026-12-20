"""Resolution of a payment instruction into concrete deposit accounts and booking centres."""

from __future__ import annotations

from dataclasses import dataclass

from agora.errors import ValidationError
from agora.models import (
    Account,
    AccountStatus,
    ConversionPreference,
    Currency,
    LegalIssuer,
    LegalIssuerStatus,
    Participant,
    ParticipantStatus,
    ParticipantType,
    PaymentFlow,
    PaymentInstruction,
)
from agora.store import Store


@dataclass(frozen=True)
class PaymentPlan:
    transaction_id: str
    instruction: PaymentInstruction
    originator: Participant
    beneficiary: Participant
    source_account: Account
    beneficiary_account: Account
    source_issuer: LegalIssuer
    delivery_issuer: LegalIssuer
    flow: PaymentFlow
    source_amount_minor: int
    delivery_amount_minor: int | None
    fx_lp: Participant | None = None
    fx_lp_source_account: Account | None = None
    fx_lp_delivery_account: Account | None = None


def _active_accounts(store: Store, participant_id: str, currency: Currency) -> list[Account]:
    return [
        a for a in store.list_accounts(participant_id, currency.value) if a.status is AccountStatus.ACTIVE
    ]


def _require_participant(store: Store, participant_id: str, role: str) -> Participant:
    participant = store.get_participant(participant_id)
    if not participant:
        raise ValidationError(f"unknown {role}: {participant_id}")
    if participant.status is not ParticipantStatus.ACTIVE:
        raise ValidationError(f"{role} is not active: {participant_id}")
    return participant


def _require_issuer(store: Store, issuer_id: str) -> LegalIssuer:
    issuer = store.get_legal_issuer(issuer_id)
    if not issuer:
        raise ValidationError(f"unknown legal issuer: {issuer_id}")
    if issuer.status is not LegalIssuerStatus.ACTIVE:
        raise ValidationError(f"legal issuer is not active: {issuer_id}")
    return issuer


def _check_account(
    store: Store,
    account: Account,
    participant: Participant,
    issuer: LegalIssuer,
    expected_currency: Currency,
    role: str,
) -> None:
    if account.participant_id != participant.id:
        raise ValidationError(f"{role} account does not belong to {participant.id}")
    if account.legal_issuer_id != issuer.id:
        raise ValidationError(f"{role} account is not at the expected legal issuer")
    if account.currency != expected_currency or issuer.currency != expected_currency:
        raise ValidationError(f"{role} account currency does not match the legal issuer")
    if account.status is not AccountStatus.ACTIVE:
        raise ValidationError(f"{role} account is not active: {account.account_id}")
    if expected_currency not in participant.permitted_currencies:
        raise ValidationError(
            f"{role} participant {participant.id} is not permitted to hold {expected_currency.value}"
        )
    if participant.id not in issuer.permitted_holder_ids:
        raise ValidationError(f"{role} participant {participant.id} is not an eligible holder of {issuer.id}")
    if account.token_address is None:
        # In the simulated deployment this is expected and explicitly represented by the adapter.
        # In the Paladin deployment the token address is populated by the bridge.
        pass


def _resolve_source_account(
    store: Store, instruction: PaymentInstruction, originator: Participant
) -> Account:
    if instruction.source_account_id:
        account = store.get_account(instruction.source_account_id)
        if not account:
            raise ValidationError(f"unknown source account: {instruction.source_account_id}")
        if account.participant_id != originator.id:
            raise ValidationError("source account does not belong to the originating corporate")
        if account.currency != instruction.source_currency:
            raise ValidationError("source account currency does not match the instruction")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError("source account is not active")
        return account
    candidates = _active_accounts(store, originator.id, instruction.source_currency)
    if not candidates:
        raise ValidationError("originating corporate has no active account in the source currency")
    if len(candidates) > 1:
        preferred = [
            a
            for a in candidates
            if store.get_legal_issuer(a.legal_issuer_id)
            and store.get_legal_issuer(a.legal_issuer_id).booking_centre_id
            == originator.primary_booking_centre
        ]
        if len(preferred) == 1:
            return preferred[0]
        raise ValidationError(
            "multiple source accounts available; specify source_account_id explicitly",
            details={"accounts": [a.account_id for a in candidates]},
        )
    return candidates[0]


def _resolve_same_currency_destination(
    store: Store, instruction: PaymentInstruction, beneficiary: Participant, source_issuer: LegalIssuer
) -> Account:
    if instruction.beneficiary_account_id:
        account = store.get_account(instruction.beneficiary_account_id)
        if not account:
            raise ValidationError(f"unknown beneficiary account: {instruction.beneficiary_account_id}")
        if account.participant_id != beneficiary.id:
            raise ValidationError("beneficiary account does not belong to the beneficiary")
        if account.currency != instruction.delivery_currency:
            raise ValidationError("beneficiary account currency does not match the instruction")
        if account.legal_issuer_id != source_issuer.id:
            raise ValidationError(
                "same-currency payment must remain with the source legal issuer; "
                "a deposit claim of a different legal entity is not equivalent"
            )
        return account
    candidates = [
        a
        for a in _active_accounts(store, beneficiary.id, instruction.delivery_currency)
        if a.legal_issuer_id == source_issuer.id
    ]
    if not candidates:
        raise ValidationError(
            "beneficiary is not eligible to receive this currency at the source legal issuer"
        )
    if len(candidates) > 1:
        raise ValidationError(
            "multiple beneficiary accounts at the source issuer; specify beneficiary_account_id"
        )
    return candidates[0]


def _resolve_fx_destination(
    store: Store, instruction: PaymentInstruction, beneficiary: Participant
) -> Account:
    if instruction.beneficiary_account_id:
        account = store.get_account(instruction.beneficiary_account_id)
        if not account:
            raise ValidationError(f"unknown beneficiary account: {instruction.beneficiary_account_id}")
        if account.participant_id != beneficiary.id:
            raise ValidationError("beneficiary account does not belong to the beneficiary")
        if account.currency != instruction.delivery_currency:
            raise ValidationError("beneficiary account currency does not match the instruction")
        return account
    candidates = _active_accounts(store, beneficiary.id, instruction.delivery_currency)
    if not candidates:
        raise ValidationError("beneficiary has no active account in the delivery currency")
    if len(candidates) > 1:
        preferred = [
            a
            for a in candidates
            if store.get_legal_issuer(a.legal_issuer_id)
            and store.get_legal_issuer(a.legal_issuer_id).booking_centre_id
            == beneficiary.primary_booking_centre
        ]
        if len(preferred) == 1:
            return preferred[0]
        raise ValidationError(
            "multiple delivery accounts available; specify beneficiary_account_id explicitly"
        )
    return candidates[0]


def build_payment_plan(store: Store, instruction: PaymentInstruction, transaction_id: str) -> PaymentPlan:
    from agora.money import Money

    originator = _require_participant(store, instruction.originating_corporate, "originating corporate")
    beneficiary = _require_participant(store, instruction.beneficiary_corporate, "beneficiary")
    if originator.type is not ParticipantType.CORPORATE:
        raise ValidationError("originating corporate must be a corporate participant")
    if beneficiary.type is not ParticipantType.CORPORATE:
        raise ValidationError("beneficiary must be a corporate participant")
    if originator.legal_entity_id != instruction.originating_legal_entity:
        raise ValidationError("originating legal entity does not match the corporate participant")
    if beneficiary.legal_entity_id != instruction.beneficiary_legal_entity:
        raise ValidationError("beneficiary legal entity does not match the beneficiary participant")
    if instruction.source_currency not in originator.permitted_currencies:
        raise ValidationError("originating corporate is not permitted to hold the source currency")
    if instruction.delivery_currency not in beneficiary.permitted_currencies:
        raise ValidationError("beneficiary is not permitted to hold the delivery currency")

    source_account = _resolve_source_account(store, instruction, originator)
    source_issuer = _require_issuer(store, source_account.legal_issuer_id)
    _check_account(
        store,
        source_account,
        originator,
        source_issuer,
        instruction.source_currency,
        "source",
    )
    source_amount_minor = Money.parse(instruction.source_amount, instruction.source_currency).minor
    if source_amount_minor <= 0:
        raise ValidationError("source amount must be positive")
    delivery_amount_minor = (
        Money.parse(instruction.delivery_amount, instruction.delivery_currency).minor
        if instruction.delivery_amount is not None
        else None
    )

    if instruction.conversion_preference is ConversionPreference.ORIGINAL_CURRENCY:
        destination = _resolve_same_currency_destination(store, instruction, beneficiary, source_issuer)
        delivery_issuer = source_issuer
        _check_account(
            store,
            destination,
            beneficiary,
            delivery_issuer,
            instruction.delivery_currency,
            "beneficiary",
        )
        fx_flow = False
        if (
            originator.primary_booking_centre == source_issuer.booking_centre_id
            and beneficiary.primary_booking_centre == source_issuer.booking_centre_id
        ):
            flow = PaymentFlow.SAME_CURRENCY
        else:
            flow = PaymentFlow.CROSS_BOOKING_CENTRE_SAME_CURRENCY
        fx_lp = None
        fx_lp_source = None
        fx_lp_delivery = None
    else:
        destination = _resolve_fx_destination(store, instruction, beneficiary)
        delivery_issuer = _require_issuer(store, destination.legal_issuer_id)
        _check_account(
            store,
            destination,
            beneficiary,
            delivery_issuer,
            instruction.delivery_currency,
            "beneficiary",
        )
        if delivery_issuer.currency != instruction.delivery_currency:
            raise ValidationError("delivery issuer currency mismatch")
        if source_issuer.id == delivery_issuer.id:
            raise ValidationError("FX requires two distinct legal deposit issuers")
        fx_flow = True
        flow = PaymentFlow.FX

        # The FX liquidity provider is a distinct participant holding deposits at both issuers.
        candidates = [p for p in store.list_participants() if p.type is ParticipantType.FX_LIQUIDITY_PROVIDER]
        if len(candidates) != 1:
            raise ValidationError("exactly one active FX liquidity provider is required")
        fx_lp = candidates[0]
        if fx_lp.status is not ParticipantStatus.ACTIVE:
            raise ValidationError("FX liquidity provider is not active")
        lp_source_accounts = _active_accounts(store, fx_lp.id, instruction.source_currency)
        lp_delivery_accounts = _active_accounts(store, fx_lp.id, instruction.delivery_currency)
        fx_lp_source = next((a for a in lp_source_accounts if a.legal_issuer_id == source_issuer.id), None)
        fx_lp_delivery = next(
            (a for a in lp_delivery_accounts if a.legal_issuer_id == delivery_issuer.id), None
        )
        if not fx_lp_source or not fx_lp_delivery:
            raise ValidationError("FX liquidity provider lacks a deposit account at a required issuer")
        _check_account(
            store,
            fx_lp_source,
            fx_lp,
            source_issuer,
            instruction.source_currency,
            "FX liquidity provider source",
        )
        _check_account(
            store,
            fx_lp_delivery,
            fx_lp,
            delivery_issuer,
            instruction.delivery_currency,
            "FX liquidity provider delivery",
        )

    if delivery_amount_minor is not None and not fx_flow:
        expected = Money.parse(instruction.source_amount, instruction.source_currency).minor
        if delivery_amount_minor != expected:
            raise ValidationError("same-currency delivery amount must equal source amount")

    return PaymentPlan(
        transaction_id=transaction_id,
        instruction=instruction,
        originator=originator,
        beneficiary=beneficiary,
        source_account=source_account,
        beneficiary_account=destination,
        source_issuer=source_issuer,
        delivery_issuer=delivery_issuer,
        flow=flow,
        source_amount_minor=source_amount_minor,
        delivery_amount_minor=delivery_amount_minor,
        fx_lp=fx_lp,
        fx_lp_source_account=fx_lp_source,
        fx_lp_delivery_account=fx_lp_delivery,
    )
