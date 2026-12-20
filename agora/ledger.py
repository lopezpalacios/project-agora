"""Booking-centre bank ledger and booking confirmations.

These ledgers are simulated accounting records. They are separate, per legal issuer, and
are deliberately not treated as proof of central-bank settlement or legal discharge.
"""

from __future__ import annotations

from typing import Any

from agora.errors import ValidationError
from agora.ids import canonical_json, isoformat_utc, sha256_hex, utcnow
from agora.models import (
    AccountStatus,
    BookingConfirmation,
    LegalIssuer,
    LegalIssuerStatus,
)
from agora.store import Store


class BankLedger:
    def __init__(self, store: Store):
        self.store = store

    @staticmethod
    def deposit_account_code(account_id: str) -> str:
        return f"DEPOSIT:{account_id}"

    @staticmethod
    def settlement_asset_code(issuer_id: str) -> str:
        return f"SETTLEMENT-ASSET:{issuer_id}"

    def _issuer(self, issuer_id: str) -> LegalIssuer:
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            raise ValidationError(f"unknown legal issuer: {issuer_id}")
        if issuer.status is not LegalIssuerStatus.ACTIVE:
            raise ValidationError(f"legal issuer is suspended: {issuer_id}")
        return issuer

    def _journal(
        self,
        *,
        payment_id: str | None,
        correlation_id: str,
        issuer: LegalIssuer,
        event_type: str,
        amount_minor: int,
        debit_account: str,
        credit_account: str,
        reference: str,
        external_ref: str | None = None,
    ) -> tuple[str, str, bool]:
        if amount_minor <= 0:
            raise ValidationError("journal amount must be positive")
        identity = {
            "correlation_id": correlation_id,
            "issuer": issuer.id,
            "event_type": event_type,
            "amount_minor": amount_minor,
            "debit_account": debit_account,
            "credit_account": credit_account,
        }
        journal_id = "JRN-" + sha256_hex(canonical_json(identity))[2:22].upper()
        entry_hash = sha256_hex(
            canonical_json({**identity, "reference": reference, "external_ref": external_ref})
        )
        now = isoformat_utc(utcnow())
        existing = self.store.query_one("SELECT id FROM bank_journals WHERE id=?", (journal_id,))
        if existing:
            return journal_id, entry_hash, False
        self.store.execute(
            "INSERT INTO bank_journals(id,correlation_id,payment_id,legal_issuer_id,booking_centre_id,"
            "event_type,currency,amount_minor,debit_account,credit_account,reference,external_ref,entry_hash,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                journal_id,
                correlation_id,
                payment_id,
                issuer.id,
                issuer.booking_centre_id,
                event_type,
                issuer.currency.value,
                amount_minor,
                debit_account,
                credit_account,
                reference,
                external_ref,
                entry_hash,
                now,
            ),
        )
        return journal_id, entry_hash, True

    def _confirmations(
        self,
        *,
        payment_id: str | None,
        correlation_id: str,
        issuer: LegalIssuer,
        journal_id: str,
        entry_hash: str,
        delegate: str,
        event_type: str,
        amount_minor: int,
        debit_account: str,
        credit_account: str,
    ) -> list[BookingConfirmation]:
        reference = f"BK-{issuer.booking_centre_id}-{journal_id[-8:]}"
        confirmations: list[BookingConfirmation] = []
        for direction, account_code in (("DEBIT", debit_account), ("CREDIT", credit_account)):
            leg_id = f"{journal_id}:{direction}:{account_code}"
            conf = BookingConfirmation(
                transaction_id=delegate,
                correlation_id=correlation_id,
                leg_id=leg_id,
                booking_centre_id=issuer.booking_centre_id,
                legal_issuer_id=issuer.id,
                currency=issuer.currency,
                amount_minor=amount_minor,
                direction=direction,
                account_code=account_code,
                journal_id=journal_id,
                ledger_tx_hash=entry_hash,
                booking_reference=reference,
            )
            self.store.save_confirmation(payment_id or delegate, conf)
            confirmations.append(conf)
        return confirmations

    def record_issuance(
        self,
        *,
        payment_id: str | None,
        correlation_id: str,
        issuer_id: str,
        to_account_id: str,
        amount_minor: int,
        reference: str,
        external_ref: str | None = None,
        transaction_id: str | None = None,
    ) -> tuple[dict[str, Any], list[BookingConfirmation]]:
        issuer = self._issuer(issuer_id)
        account = self.store.get_account(to_account_id)
        if not account or account.legal_issuer_id != issuer.id:
            raise ValidationError("issuance account does not belong to the legal issuer")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError("issuance account is not active")
        debit = self.settlement_asset_code(issuer.id)
        credit = self.deposit_account_code(account.account_id)
        journal_id, entry_hash, created = self._journal(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            event_type="ISSUANCE",
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
            reference=reference,
            external_ref=external_ref,
        )
        confirmations = self._confirmations(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            journal_id=journal_id,
            entry_hash=entry_hash,
            delegate=transaction_id or correlation_id,
            event_type="ISSUANCE",
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
        )
        return self._journal_info(journal_id, issuer, amount_minor, "ISSUANCE", debit, credit), confirmations

    def record_redemption(
        self,
        *,
        payment_id: str | None,
        correlation_id: str,
        issuer_id: str,
        from_account_id: str,
        amount_minor: int,
        reference: str,
        external_ref: str | None = None,
        transaction_id: str | None = None,
    ) -> tuple[dict[str, Any], list[BookingConfirmation]]:
        issuer = self._issuer(issuer_id)
        account = self.store.get_account(from_account_id)
        if not account or account.legal_issuer_id != issuer.id:
            raise ValidationError("redemption account does not belong to the legal issuer")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError("redemption account is not active")
        debit = self.deposit_account_code(account.account_id)
        credit = self.settlement_asset_code(issuer.id)
        journal_id, entry_hash, _ = self._journal(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            event_type="REDEMPTION",
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
            reference=reference,
            external_ref=external_ref,
        )
        confirmations = self._confirmations(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            journal_id=journal_id,
            entry_hash=entry_hash,
            delegate=transaction_id or correlation_id,
            event_type="REDEMPTION",
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
        )
        return self._journal_info(
            journal_id, issuer, amount_minor, "REDEMPTION", debit, credit
        ), confirmations

    def record_transfer(
        self,
        *,
        payment_id: str | None,
        correlation_id: str,
        issuer_id: str,
        source_account_id: str,
        destination_account_id: str,
        amount_minor: int,
        reference: str,
        event_type: str = "TRANSFER",
        external_ref: str | None = None,
        transaction_id: str | None = None,
    ) -> tuple[dict[str, Any], list[BookingConfirmation]]:
        issuer = self._issuer(issuer_id)
        source = self.store.get_account(source_account_id)
        destination = self.store.get_account(destination_account_id)
        if not source or not destination:
            raise ValidationError("transfer account is unknown")
        if source.legal_issuer_id != issuer.id or destination.legal_issuer_id != issuer.id:
            raise ValidationError("both accounts must belong to the same legal issuer")
        if source.status is not AccountStatus.ACTIVE or destination.status is not AccountStatus.ACTIVE:
            raise ValidationError("both transfer accounts must be active")
        if source.account_id == destination.account_id:
            raise ValidationError("transfer source and destination must differ")
        debit = self.deposit_account_code(source.account_id)
        credit = self.deposit_account_code(destination.account_id)
        journal_id, entry_hash, _ = self._journal(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            event_type=event_type,
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
            reference=reference,
            external_ref=external_ref,
        )
        confirmations = self._confirmations(
            payment_id=payment_id,
            correlation_id=correlation_id,
            issuer=issuer,
            journal_id=journal_id,
            entry_hash=entry_hash,
            delegate=transaction_id or correlation_id,
            event_type=event_type,
            amount_minor=amount_minor,
            debit_account=debit,
            credit_account=credit,
        )
        return self._journal_info(journal_id, issuer, amount_minor, event_type, debit, credit), confirmations

    def _journal_info(
        self,
        journal_id: str,
        issuer: LegalIssuer,
        amount_minor: int,
        event_type: str,
        debit_account: str,
        credit_account: str,
    ) -> dict[str, Any]:
        return {
            "journal_id": journal_id,
            "booking_centre_id": issuer.booking_centre_id,
            "legal_issuer_id": issuer.id,
            "currency": issuer.currency.value,
            "amount_minor": amount_minor,
            "event_type": event_type,
            "debit_account": debit_account,
            "credit_account": credit_account,
        }

    def deposit_balance(self, account_id: str) -> int:
        code = self.deposit_account_code(account_id)
        row = self.store.query_one(
            "SELECT COALESCE(SUM(CASE WHEN credit_account=? THEN amount_minor ELSE 0 END),0) - "
            "COALESCE(SUM(CASE WHEN debit_account=? THEN amount_minor ELSE 0 END),0) AS balance "
            "FROM bank_journals WHERE credit_account=? OR debit_account=?",
            (code, code, code, code),
        )
        return int(row["balance"]) if row else 0

    def total_deposit_liability(self, issuer_id: str) -> int:
        prefix = "DEPOSIT:"
        row = self.store.query_one(
            "SELECT COALESCE(SUM(CASE WHEN credit_account LIKE ? THEN amount_minor ELSE 0 END),0) - "
            "COALESCE(SUM(CASE WHEN debit_account LIKE ? THEN amount_minor ELSE 0 END),0) AS total "
            "FROM bank_journals WHERE legal_issuer_id=?",
            (prefix + "%", prefix + "%", issuer_id),
        )
        return int(row["total"]) if row else 0

    def journals(self, payment_id: str) -> list[dict[str, Any]]:
        rows = self.store.query_all(
            "SELECT * FROM bank_journals WHERE payment_id=? ORDER BY created_at", (payment_id,)
        )
        return [dict(row) for row in rows]

    def entry_history(self, account_id: str) -> list[dict[str, Any]]:
        code = self.deposit_account_code(account_id)
        rows = self.store.query_all(
            "SELECT * FROM bank_journals WHERE debit_account=? OR credit_account=? ORDER BY created_at",
            (code, code),
        )
        return [dict(row) for row in rows]

    def reconstruct_confirmation(self, payment_id: str) -> str:
        """Produce a stable reference over all booking confirmations for a payment."""
        confirmations = self.store.get_confirmations(payment_id)
        return sha256_hex(
            canonical_json(
                [
                    {
                        "leg_id": c.leg_id,
                        "status": c.settlement_status.value,
                        "hash": c.ledger_tx_hash,
                    }
                    for c in confirmations
                ]
            )
        )
