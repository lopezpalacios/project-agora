"""Deposit issuance and redemption at a booking centre's legal issuer.

The token operation is performed by the configured token network adapter. The simulated
adapter is a test double; a real deployment uses Paladin Noto with the same lifecycle
call sites.
"""

from __future__ import annotations

from typing import Any

from agora.adapters.token import TokenNetwork
from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.errors import ConflictError, NotFoundError, PermissionDenied, ValidationError
from agora.finality import FinalityService
from agora.ids import canonical_json, new_id, sha256_hex
from agora.ledger import BankLedger
from agora.models import LegalIssuer, LegalIssuerStatus
from agora.store import Store


class DepositService:
    def __init__(
        self,
        *,
        store: Store,
        config: AgoraConfig,
        auth: AuthService,
        tokens: TokenNetwork,
        ledger: BankLedger,
        finality: FinalityService,
    ):
        self.store = store
        self.config = config
        self.auth = auth
        self.tokens = tokens
        self.ledger = ledger
        self.finality = finality

    def _issuer(self, issuer_id: str) -> LegalIssuer:
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            raise NotFoundError(f"unknown legal issuer: {issuer_id}")
        if issuer.status is not LegalIssuerStatus.ACTIVE:
            raise ValidationError(f"legal issuer is not active: {issuer_id}")
        return issuer

    def _authorize_issuer_operator(self, actor_id: str, issuer: LegalIssuer, operation: str) -> None:
        actor = self.auth.require(actor_id, f"{operation}.execute:{issuer.id}")
        if actor.participant_id != issuer.booking_centre_id:
            raise PermissionDenied(
                "issuer operators must act for the booking centre that owns the legal issuer"
            )
        permissions = (
            issuer.issuance_permissions if operation == "issuance" else issuer.redemption_permissions
        )
        if issuer.booking_centre_id not in permissions:
            raise PermissionDenied(
                f"booking centre {issuer.booking_centre_id} is not permitted to perform {operation}"
            )

    def _validate_account(self, issuer: LegalIssuer, account_id: str, operation: str) -> None:
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError(f"unknown account: {account_id}")
        if account.legal_issuer_id != issuer.id:
            raise ValidationError(f"{operation} account does not belong to {issuer.id}")
        if account.currency != issuer.currency:
            raise ValidationError(f"{operation} account currency does not match issuer currency")
        participant = self.store.get_participant(account.participant_id)
        if not participant:
            raise ValidationError("account participant is missing")
        if issuer.id != account.legal_issuer_id:
            raise ValidationError("account issuer mismatch")
        if participant.id not in issuer.permitted_holder_ids:
            raise ValidationError("account holder is not a permitted holder of the legal issuer")
        from agora.models import AccountStatus, ParticipantStatus

        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError(f"{operation} account is not active")
        if participant.status is not ParticipantStatus.ACTIVE:
            raise ValidationError(f"{operation} account holder is not active")

    def _idempotency(self, scope: str, key: str | None, request_hash: str) -> dict[str, Any] | None:
        if not key:
            return None
        existing = self.store.get_idempotency(scope, key)
        if not existing:
            return None
        if existing["request_hash"] != request_hash:
            raise ConflictError(
                "idempotency key was already used with different request content",
                details={"scope": scope, "idempotency_key": key},
            )
        response = existing["response"]
        if response.get("status") in {"IN_PROGRESS", "FAILED_NEEDS_RECONCILIATION"}:
            raise ConflictError(
                "a previous attempt is in progress or failed and requires reconciliation",
                details={"status": response.get("status"), "transaction_id": response.get("transaction_id")},
            )
        return response

    def issue(
        self,
        *,
        actor_id: str,
        issuer_id: str,
        account_id: str,
        amount_minor: int,
        reference: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        issuer = self._issuer(issuer_id)
        self._authorize_issuer_operator(actor_id, issuer, "issuance")
        self._validate_account(issuer, account_id, "issuance")
        if amount_minor <= 0:
            raise ValidationError("issuance amount must be positive")
        if issuer.transaction_limit_minor and amount_minor > issuer.transaction_limit_minor:
            raise ValidationError("issuance amount exceeds legal issuer transaction limit")
        request_hash = sha256_hex(
            canonical_json(
                {
                    "actor": actor_id,
                    "issuer": issuer_id,
                    "account": account_id,
                    "amount_minor": amount_minor,
                    "reference": reference,
                }
            )
        )
        scope = f"deposit.issue:{actor_id}"
        replay = self._idempotency(scope, idempotency_key, request_hash)
        if replay:
            replay["idempotent_replay"] = True
            return replay
        transaction_id = new_id("DEP")
        if idempotency_key:
            self.store.put_idempotency(
                scope,
                idempotency_key,
                request_hash,
                202,
                {"status": "IN_PROGRESS", "transaction_id": transaction_id},
            )
        try:
            receipt = self.tokens.mint(
                issuer_id,
                account_id,
                amount_minor,
                transaction_id,
                operation_key=transaction_id,
            )
            journal, confirmations = self.ledger.record_issuance(
                payment_id=transaction_id,
                correlation_id=transaction_id,
                issuer_id=issuer_id,
                to_account_id=account_id,
                amount_minor=amount_minor,
                reference=reference,
                external_ref=receipt.external_ref,
                transaction_id=transaction_id,
            )
        except Exception:
            # The token operation may have committed even if ledger booking failed. A
            # subsequent retry must not blindly mint/burn again: reconciliation is required.
            if idempotency_key:
                self.store.put_idempotency(
                    scope,
                    idempotency_key,
                    request_hash,
                    500,
                    {"status": "FAILED_NEEDS_RECONCILIATION", "transaction_id": transaction_id},
                )
            self.store.add_audit(actor_id, "deposit.issue", transaction_id, {"stage": "failed"})
            raise
        finality = self._finalize_if_auto(transaction_id, issuer_id, actor_id)
        confirmations = self.store.get_confirmations(transaction_id)
        result = {
            "status": "COMPLETED",
            "operation": "ISSUANCE",
            "transaction_id": transaction_id,
            "issuer_id": issuer_id,
            "booking_centre_id": issuer.booking_centre_id,
            "account_id": account_id,
            "currency": issuer.currency.value,
            "amount_minor": amount_minor,
            "reference": reference,
            "token_receipt": receipt.model_dump(mode="json"),
            "journal": journal,
            "confirmations": [c.model_dump(mode="json") for c in confirmations],
            "finality": finality,
            "idempotent_replay": False,
        }
        self.store.add_audit(
            actor_id,
            "deposit.issue",
            transaction_id,
            {"issuer_id": issuer_id, "amount_minor": amount_minor},
        )
        if idempotency_key:
            self.store.put_idempotency(scope, idempotency_key, request_hash, 202, result)
        return result

    def redeem(
        self,
        *,
        actor_id: str,
        issuer_id: str,
        account_id: str,
        amount_minor: int,
        reference: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        issuer = self._issuer(issuer_id)
        self._authorize_issuer_operator(actor_id, issuer, "redemption")
        self._validate_account(issuer, account_id, "redemption")
        if amount_minor <= 0:
            raise ValidationError("redemption amount must be positive")
        if issuer.transaction_limit_minor and amount_minor > issuer.transaction_limit_minor:
            raise ValidationError("redemption amount exceeds legal issuer transaction limit")
        request_hash = sha256_hex(
            canonical_json(
                {
                    "actor": actor_id,
                    "issuer": issuer_id,
                    "account": account_id,
                    "amount_minor": amount_minor,
                    "reference": reference,
                }
            )
        )
        scope = f"deposit.redeem:{actor_id}"
        replay = self._idempotency(scope, idempotency_key, request_hash)
        if replay:
            replay["idempotent_replay"] = True
            return replay
        transaction_id = new_id("RED")
        if idempotency_key:
            self.store.put_idempotency(
                scope,
                idempotency_key,
                request_hash,
                202,
                {"status": "IN_PROGRESS", "transaction_id": transaction_id},
            )
        try:
            receipt = self.tokens.burn(
                issuer_id,
                account_id,
                amount_minor,
                transaction_id,
                operation_key=transaction_id,
            )
            journal, confirmations = self.ledger.record_redemption(
                payment_id=transaction_id,
                correlation_id=transaction_id,
                issuer_id=issuer_id,
                from_account_id=account_id,
                amount_minor=amount_minor,
                reference=reference,
                external_ref=receipt.external_ref,
                transaction_id=transaction_id,
            )
        except Exception:
            if idempotency_key:
                self.store.put_idempotency(
                    scope,
                    idempotency_key,
                    request_hash,
                    500,
                    {"status": "FAILED_NEEDS_RECONCILIATION", "transaction_id": transaction_id},
                )
            self.store.add_audit(actor_id, "deposit.redeem", transaction_id, {"stage": "failed"})
            raise
        finality = self._finalize_if_auto(transaction_id, issuer_id, actor_id)
        confirmations = self.store.get_confirmations(transaction_id)
        result = {
            "status": "COMPLETED",
            "operation": "REDEMPTION",
            "transaction_id": transaction_id,
            "issuer_id": issuer_id,
            "booking_centre_id": issuer.booking_centre_id,
            "account_id": account_id,
            "currency": issuer.currency.value,
            "amount_minor": amount_minor,
            "reference": reference,
            "token_receipt": receipt.model_dump(mode="json"),
            "journal": journal,
            "confirmations": [c.model_dump(mode="json") for c in confirmations],
            "finality": finality,
            "idempotent_replay": False,
        }
        self.store.add_audit(
            actor_id,
            "deposit.redeem",
            transaction_id,
            {"issuer_id": issuer_id, "amount_minor": amount_minor},
        )
        if idempotency_key:
            self.store.put_idempotency(scope, idempotency_key, request_hash, 202, result)
        return result

    def _finalize_if_auto(self, transaction_id: str, issuer_id: str, actor_id: str) -> dict[str, Any]:
        issuer = self._issuer(issuer_id)
        if issuer.auto_finality:
            self.finality.confirm_finality(transaction_id, issuer_id)
        return self.finality.finality_summary(transaction_id)

    def finalize(self, *, transaction_id: str, issuer_id: str, actor_id: str) -> dict[str, Any]:
        self._issuer(issuer_id)
        confirmations = self.finality.confirm_finality(transaction_id, issuer_id, actor_id=actor_id)
        return {
            "transaction_id": transaction_id,
            "issuer_id": issuer_id,
            "confirmations": [c.model_dump(mode="json") for c in confirmations],
            "finality": self.finality.finality_summary(transaction_id),
        }
