"""Booking-centre financial finality.

Chain finality (or a Noto receipt), accounting booking, booking-centre finality and legal
discharge are distinct. This service models only the PoC booking-centre step. Finality is
recorded against a booking centre's own legal issuer and never inferred from a TokenReceipt.
"""

from __future__ import annotations

from typing import Any

from agora.auth import AuthService
from agora.errors import NotFoundError, PermissionDenied
from agora.ids import utcnow
from agora.models import BookingConfirmation, BookingStatus, LegalIssuer
from agora.store import Store


class FinalityService:
    def __init__(self, store: Store, auth: AuthService):
        self.store = store
        self.auth = auth

    def confirm_finality(
        self,
        payment_id: str,
        issuer_id: str,
        *,
        actor_id: str | None = None,
        evidence_reference: str | None = None,
    ) -> list[BookingConfirmation]:
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            raise NotFoundError(f"unknown legal issuer: {issuer_id}")
        confirmations = [
            c for c in self.store.get_confirmations(payment_id) if c.legal_issuer_id == issuer_id
        ]
        if not confirmations:
            raise NotFoundError(f"no booking confirmation for issuer {issuer_id} and payment {payment_id}")
        if actor_id is not None:
            self.auth.require(actor_id, f"finality.finalize:{issuer_id}")
        elif not issuer.auto_finality:
            raise PermissionDenied(
                f"legal issuer {issuer_id} requires an explicit booking-centre finality officer",
                details={"issuer": issuer_id, "policy": "manual_finality"},
            )
        updated: list[BookingConfirmation] = []
        for confirmation in confirmations:
            if confirmation.settlement_status is BookingStatus.FINAL:
                updated.append(confirmation)
                continue
            if confirmation.settlement_status is not BookingStatus.BOOKED:
                raise PermissionDenied(
                    "only BOOKED confirmations can be finalised",
                    details={"status": confirmation.settlement_status.value},
                )
            confirmation.settlement_status = BookingStatus.FINAL
            confirmation.confirmation_timestamp = utcnow()
            confirmation.evidence_reference = evidence_reference or confirmation.evidence_reference
            self.store.save_confirmation(payment_id, confirmation)
            updated.append(confirmation)
        self.store.add_audit(
            actor_id or f"SYSTEM-AUTO-FINALITY:{issuer.booking_centre_id}",
            "booking.finality",
            payment_id,
            {
                "issuer_id": issuer_id,
                "booking_centre_id": issuer.booking_centre_id,
                "confirmations": [c.leg_id for c in updated],
                "evidence_reference": evidence_reference,
            },
        )
        return updated

    def finality_summary(self, payment_id: str) -> dict[str, Any]:
        confirmations = self.store.get_confirmations(payment_id)
        by_issuer: dict[str, list[BookingConfirmation]] = {}
        for confirmation in confirmations:
            by_issuer.setdefault(confirmation.legal_issuer_id, []).append(confirmation)
        return {
            "payment_id": payment_id,
            "issuers": {
                issuer_id: {
                    "booking_centre_id": values[0].booking_centre_id,
                    "all_final": all(v.settlement_status is BookingStatus.FINAL for v in values),
                    "confirmations": [v.model_dump(mode="json") for v in values],
                }
                for issuer_id, values in by_issuer.items()
            },
            "all_final": bool(confirmations)
            and all(c.settlement_status is BookingStatus.FINAL for c in confirmations),
        }

    def issuer_policy(self, issuer: LegalIssuer) -> dict[str, Any]:
        return {
            "legal_issuer_id": issuer.id,
            "booking_centre_id": issuer.booking_centre_id,
            "auto_finality": issuer.auto_finality,
            "notary_identity": issuer.notary_identity,
            "deposit_liability_ledger_ref": issuer.deposit_liability_ledger_ref,
            "legal_discharge": "NOT_ASSESSED_IN_POC",
        }
