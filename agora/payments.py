"""Corporate payment orchestration.

The orchestrator coordinates a saga, but only a booking centre can make its own accounting
booking final. Chain confirmation, token transfer, bank booking, and finality are separate
states and evidence events.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agora.adapters.token import PvPLeg, TokenNetwork
from agora.auth import AuthService
from agora.compliance import ComplianceService
from agora.config import AgoraConfig
from agora.errors import (
    AgoraError,
    ConflictError,
    NotFoundError,
    PermissionDenied,
    QuoteExpired,
    ValidationError,
)
from agora.evidence import EvidenceService
from agora.finality import FinalityService
from agora.fx import FXService
from agora.ids import canonical_json, isoformat_utc, new_id, sha256_hex, utcnow
from agora.ledger import BankLedger
from agora.models import (
    BookingStatus,
    FXQuote,
    PaymentFlow,
    PaymentInstruction,
    PaymentRecord,
    PaymentState,
    QuoteStatus,
)
from agora.planning import PaymentPlan, build_payment_plan
from agora.store import Store

FINAL_STATES = {PaymentState.SETTLED, PaymentState.REJECTED, PaymentState.FAILED, PaymentState.CANCELLED}


@dataclass
class PaymentResult:
    payment: PaymentRecord
    quote: FXQuote | None = None
    replayed: bool = False


class PaymentOrchestrator:
    def __init__(
        self,
        *,
        store: Store,
        config: AgoraConfig,
        auth: AuthService,
        tokens: TokenNetwork,
        ledger: BankLedger,
        evidence: EvidenceService,
        compliance: ComplianceService,
        fx: FXService,
        finality: FinalityService,
        clock=utcnow,
    ):
        self.store = store
        self.config = config
        self.auth = auth
        self.tokens = tokens
        self.ledger = ledger
        self.evidence = evidence
        self.compliance = compliance
        self.fx = fx
        self.finality = finality
        self.clock = clock
        self.reconciler: Any | None = None

    # ---- public operations ---------------------------------------------------

    def submit(
        self, instruction: PaymentInstruction, actor_id: str, idempotency_key: str | None = None
    ) -> PaymentResult:
        actor = self.auth.require(actor_id, "payment.initiate")
        if actor.participant_id != instruction.originating_corporate:
            raise PermissionDenied(
                "the authenticated corporate actor does not match the originating corporate"
            )
        business_payload = instruction.model_dump(
            mode="json", exclude={"transaction_id", "authorisation_details"}
        )
        business_hash = sha256_hex(canonical_json({"actor": actor.id, "instruction": business_payload}))
        supplied_txid = instruction.transaction_id

        # A retry of an existing end-to-end transaction ID is safe only for the same actor and payload.
        if supplied_txid:
            existing = self.store.get_payment_by_transaction_id(supplied_txid)
            if existing:
                self._assert_duplicate_matches(existing, actor.id, business_hash)
                return self._replay_result(existing)
        if idempotency_key:
            replay = self._idempotency_replay(
                scope=self._scope("payment.submit", actor.id), key=idempotency_key, request_hash=business_hash
            )
            if replay:
                payment = self.store.get_payment(replay["payment_id"])
                if not payment:
                    raise ConflictError("idempotency record references a missing payment")
                return self._replay_result(payment)

        transaction_id = supplied_txid or new_id("TXN")
        effective_instruction = instruction.model_copy(
            update={
                "transaction_id": transaction_id,
                "authorisation_details": {
                    "client_supplied": instruction.authorisation_details,
                    "verified": {
                        "actor_id": actor.id,
                        "participant_id": actor.participant_id,
                        "authentication_method": "agora-bearer-token",
                        "authenticated_at": isoformat_utc(self.clock()),
                    },
                },
            }
        )
        plan = build_payment_plan(self.store, effective_instruction, transaction_id)
        approval_decision = self.compliance.evaluate(plan)

        record = self._new_payment_record(plan, actor.id, business_hash)
        self.store.save_payment(record)
        self.store.add_payment_event(
            record.id,
            "payment.received",
            PaymentState.RECEIVED,
            {"transaction_id": record.transaction_id, "flow": record.flow.value},
        )
        if idempotency_key:
            self.store.put_idempotency(
                self._scope("payment.submit", actor.id),
                idempotency_key,
                business_hash,
                202,
                {"payment_id": record.id, "transaction_id": record.transaction_id},
            )
        self.store.add_audit(actor.id, "payment.submit", record.id, {"flow": record.flow.value})

        # Balance and legal-issuer limit checks happen before any token state change.
        source_available = self.tokens.available_balance(plan.source_account.account_id)
        bank_liability = self.ledger.deposit_balance(plan.source_account.account_id)
        if source_available < plan.source_amount_minor or bank_liability < plan.source_amount_minor:
            record.rejection_reason = "insufficient available deposit balance"
            self._reject(
                record,
                "payment.rejected",
                {
                    "reason": "insufficient_balance",
                    "token_available_minor": source_available,
                    "bank_deposit_balance_minor": bank_liability,
                    "required_minor": plan.source_amount_minor,
                },
            )
            return PaymentResult(record)

        self._transition(
            record, PaymentState.VALIDATED, "payment.validated", {"plan": self._plan_summary(plan)}
        )
        record.metadata["compliance"] = approval_decision.as_dict()

        if not approval_decision.approved:
            record.rejection_reason = "; ".join(approval_decision.reasons)
            self._reject(
                record,
                "payment.compliance_rejected",
                {"reasons": approval_decision.reasons, "policy_version": approval_decision.policy_version},
            )
            return PaymentResult(record)
        self._transition(
            record,
            PaymentState.COMPLIANCE_APPROVED,
            "payment.compliance_approved",
            {"policy_version": approval_decision.policy_version},
        )

        # Evidence chain is completed as configured. FX acceptance evidence is added on acceptance.
        try:
            self._create_pre_execution_evidence(record, plan)
        except AgoraError as exc:
            self._fail(record, "evidence_failure", exc)
            raise
        if any(record.metadata.get("evidence_chain", [])):
            self._transition(
                record,
                PaymentState.EVIDENCE_ATTESTED,
                "payment.evidence_attested",
                {"evidence_count": len(record.metadata.get("evidence_chain", []))},
            )

        if plan.flow is PaymentFlow.FX:
            return self._submit_fx(record, plan)
        self._execute_same_currency(record, plan)
        return PaymentResult(record)

    def accept_quote(
        self,
        payment_id: str,
        quote_id: str,
        actor_id: str,
        idempotency_key: str | None = None,
    ) -> PaymentResult:
        record = self.get_payment(payment_id)
        actor = self.auth.require(actor_id, "payment.initiate")
        if actor.participant_id != record.instruction.originating_corporate:
            raise PermissionDenied("only the originating corporate may accept the FX quote")
        request_hash = sha256_hex(
            canonical_json({"payment_id": payment_id, "quote_id": quote_id, "actor": actor.id})
        )
        if idempotency_key:
            replay = self._idempotency_replay(
                scope=self._scope("payment.accept_quote", actor.id),
                key=idempotency_key,
                request_hash=request_hash,
            )
            if replay:
                payment = self.store.get_payment(replay["payment_id"])
                return self._replay_result(payment)
        if record.quote_id != quote_id:
            raise ValidationError("quote id does not belong to this payment")
        if record.state in {PaymentState.SETTLED, PaymentState.BOOKED, PaymentState.TOKEN_CONFIRMED}:
            return self._replay_result(record)
        if record.state is not PaymentState.AWAITING_QUOTE:
            raise ConflictError(
                f"payment is not awaiting a quote (state={record.state.value})",
                details={"payment_id": payment_id},
            )
        quote = self.store.get_quote(quote_id)
        if not quote:
            raise NotFoundError(f"unknown FX quote: {quote_id}")
        if quote.transaction_id and quote.transaction_id != record.transaction_id:
            raise ValidationError("quote is bound to a different transaction")
        plan = self._plan_from_record(record)
        if self.clock() >= quote.expires_at or quote.status is QuoteStatus.EXPIRED:
            quote.status = QuoteStatus.EXPIRED
            self.store.save_quote(quote)
            record.rejection_reason = "FX quote expired"
            self._reject(
                record,
                "payment.quote_expired",
                {"quote_id": quote_id, "expires_at": isoformat_utc(quote.expires_at)},
            )
            raise QuoteExpired(
                "FX quote has expired",
                details={
                    "payment_id": record.id,
                    "quote_id": quote_id,
                    "expires_at": isoformat_utc(quote.expires_at),
                },
            )
        if quote.status is not QuoteStatus.ACTIVE:
            raise ConflictError(f"FX quote is not active (status={quote.status.value})")

        destination_minor = self.fx.destination_amount(quote, plan.source_amount_minor)
        if (
            record.instruction.delivery_amount is not None
            and record.instruction.delivery_amount != 0
            and plan.delivery_amount_minor != destination_minor
        ):
            record.rejection_reason = "instructed delivery amount does not match executable quote"
            self._reject(
                record,
                "payment.quote_mismatch",
                {
                    "instructed_delivery_minor": plan.delivery_amount_minor,
                    "quote_delivery_minor": destination_minor,
                },
            )
            raise ValidationError(
                "instructed delivery amount does not match the executable quote",
                details={
                    "instructed_delivery_minor": plan.delivery_amount_minor,
                    "quote_delivery_minor": destination_minor,
                },
            )

        if plan.fx_lp is None or plan.fx_lp_source_account is None or plan.fx_lp_delivery_account is None:
            raise ValidationError("FX plan is incomplete")
        if self.tokens.available_balance(plan.source_account.account_id) < plan.source_amount_minor:
            record.rejection_reason = "source balance no longer available"
            self._reject(record, "payment.rejected", {"reason": "insufficient_balance"})
            return PaymentResult(record)
        lp_liquidity = self.tokens.available_balance(plan.fx_lp_delivery_account.account_id)
        if lp_liquidity < destination_minor:
            record.rejection_reason = "FX liquidity provider cannot cover the delivery leg"
            self._reject(
                record,
                "payment.fx_liquidity_rejected",
                {
                    "liquidity_provider": plan.fx_lp.id,
                    "available_minor": lp_liquidity,
                    "required_minor": destination_minor,
                },
            )
            return PaymentResult(record)

        try:
            accepted_quote = self.fx.accept_quote(quote_id, actor_id, now=self.clock())
        except QuoteExpired:
            record.rejection_reason = "FX quote expired during acceptance"
            self._reject(record, "payment.quote_expired", {"quote_id": quote_id})
            raise

        record.delivery_amount_minor = destination_minor
        record.quote_id = quote_id
        record.metadata["quote"] = {
            "quote_id": quote_id,
            "reference_rate": str(quote.reference_rate),
            "executable_rate": str(quote.rate),
            "fee_bps": str(quote.fee_bps),
            "fixed_fee_minor": quote.fixed_fee_minor,
            "expires_at": isoformat_utc(quote.expires_at),
            "delivery_amount_minor": destination_minor,
            "fee_amount_minor": self.fx.fee_amount(quote, plan.source_amount_minor),
            "liquidity_provider_id": quote.liquidity_provider_id,
        }
        if idempotency_key:
            self.store.put_idempotency(
                self._scope("payment.accept_quote", actor.id),
                idempotency_key,
                request_hash,
                202,
                {"payment_id": record.id, "transaction_id": record.transaction_id},
            )
        self._transition(
            record,
            PaymentState.QUOTE_ACCEPTED,
            "payment.quote_accepted",
            {"quote_id": quote_id, "delivery_amount_minor": destination_minor},
        )
        try:
            self._attest(
                record,
                plan,
                schema_name="fx_quote_acceptance",
                issuer_id=plan.source_issuer.id,
                recipient=plan.fx_lp.legal_entity_id
                if plan.fx_lp
                else record.instruction.beneficiary_legal_entity,
                issuing_entity=record.instruction.originating_legal_entity,
                attestor=self.config.paladin.participant_identities.get(
                    plan.originator.id, self.config.evidence.orchestrator_identity
                ),
            )
        except AgoraError as exc:
            self._fail(record, "evidence_failure", exc)
            raise
        self._transition(
            record,
            PaymentState.EVIDENCE_ATTESTED,
            "payment.evidence_attested",
            {"evidence_count": len(record.metadata.get("evidence_chain", []))},
        )

        legs = [
            PvPLeg(
                issuer_id=plan.source_issuer.id,
                source_account_id=plan.source_account.account_id,
                destination_account_id=plan.fx_lp_source_account.account_id,
                amount_minor=plan.source_amount_minor,
            ),
            PvPLeg(
                issuer_id=plan.delivery_issuer.id,
                source_account_id=plan.fx_lp_delivery_account.account_id,
                destination_account_id=plan.beneficiary_account.account_id,
                amount_minor=destination_minor,
            ),
        ]
        try:
            handle = self.tokens.prepare_pvp(record.transaction_id, legs, record.correlation_id)
        except AgoraError as exc:
            self._fail(record, "pvp_prepare_failure", exc)
            raise
        record.metadata["pvp_handle_id"] = handle.id
        record.metadata["pvp_prepare"] = handle.model_dump(mode="json")
        self._transition(
            record,
            PaymentState.RESERVED,
            "payment.pvp_reserved",
            {
                "handle_id": handle.id,
                "atomic_pvp": self.tokens.supports_atomic_pvp,
                "adapter": self.tokens.name,
                "legs": [leg.__dict__ for leg in legs],
            },
        )
        try:
            receipt = self.tokens.commit_pvp(handle.id)
        except AgoraError as exc:
            aborted = False
            try:
                self.tokens.abort_pvp(handle.id)
                aborted = True
            except AgoraError:
                aborted = False
            record.metadata["pvp_abort"] = {"aborted": aborted}
            self._fail(record, "pvp_commit_failure", exc, aborted=aborted)
            raise
        record.metadata["token_receipts"] = [
            *record.metadata.get("token_receipts", []),
            receipt.model_dump(mode="json"),
        ]
        self._transition(
            record,
            PaymentState.TOKEN_CONFIRMED,
            "payment.token_confirmed",
            {
                "external_ref": receipt.external_ref,
                "adapter": receipt.adapter,
                "atomic_pvp": self.tokens.supports_atomic_pvp,
            },
        )
        self._book_fx_legs(record, plan, receipt.external_ref)
        self._transition(
            record,
            PaymentState.BOOKED,
            "payment.booked",
            {
                "booking_centres": [
                    plan.source_issuer.booking_centre_id,
                    plan.delivery_issuer.booking_centre_id,
                ],
                "journals": record.metadata.get("journals", []),
            },
        )
        self._finalize_and_settle(record)
        return PaymentResult(record, quote=accepted_quote)

    def finalize_payment(self, payment_id: str, issuer_id: str, actor_id: str) -> PaymentResult:
        record = self.get_payment(payment_id)
        if record.state is PaymentState.SETTLED:
            return self._replay_result(record)
        if record.state is not PaymentState.BOOKED:
            raise ConflictError(
                f"payment is not ready for finality (state={record.state.value})",
                details={"payment_id": payment_id},
            )
        expected = set(record.metadata.get("expected_issuers", []))
        if issuer_id not in expected:
            raise ValidationError("issuer is not a booking centre for this payment")
        self.finality.confirm_finality(record.transaction_id, issuer_id, actor_id=actor_id)
        self.store.add_audit(actor_id, "payment.finality", payment_id, {"issuer_id": issuer_id})
        self.store.add_payment_event(
            record.id,
            "payment.booking_centre_final",
            record.state,
            {"issuer_id": issuer_id, "actor_id": actor_id},
        )
        self._finalize_and_settle(record)
        return self._replay_result(record)

    def get_payment(self, payment_id: str) -> PaymentRecord:
        record = self.store.get_payment(payment_id)
        if not record:
            raise NotFoundError(f"unknown payment: {payment_id}")
        return record

    def get_quote_for_payment(self, record: PaymentRecord) -> FXQuote | None:
        return self.store.get_quote(record.quote_id) if record.quote_id else None

    # ---- submission helpers -------------------------------------------------

    def _new_payment_record(self, plan: PaymentPlan, actor_id: str, business_hash: str) -> PaymentRecord:
        issuer_ids = [plan.source_issuer.id]
        if plan.flow is PaymentFlow.FX:
            issuer_ids.append(plan.delivery_issuer.id)
        record = PaymentRecord(
            transaction_id=plan.transaction_id,
            correlation_id=plan.transaction_id,
            flow=plan.flow,
            state=PaymentState.RECEIVED,
            instruction=plan.instruction,
            source_account_id=plan.source_account.account_id,
            beneficiary_account_id=plan.beneficiary_account.account_id,
            source_legal_issuer_id=plan.source_issuer.id,
            delivery_legal_issuer_id=plan.delivery_issuer.id,
            source_amount_minor=plan.source_amount_minor,
            delivery_amount_minor=plan.delivery_amount_minor,
            fx_counterparty_id=plan.fx_lp.id if plan.fx_lp else None,
            fx_counterparty_source_account_id=(
                plan.fx_lp_source_account.account_id if plan.fx_lp_source_account else None
            ),
            fx_counterparty_delivery_account_id=(
                plan.fx_lp_delivery_account.account_id if plan.fx_lp_delivery_account else None
            ),
            metadata={
                "initiated_by_actor": actor_id,
                "business_hash": business_hash,
                "expected_issuers": issuer_ids,
                "evidence_chain": [],
                "journals": [],
                "token_receipts": [],
                "source_booking_centre_id": plan.source_issuer.booking_centre_id,
                "delivery_booking_centre_id": plan.delivery_issuer.booking_centre_id,
            },
        )
        record.metadata["instruction_hash"] = self._instruction_hash(record)
        return record

    def _instruction_hash(self, record: PaymentRecord) -> str:
        payload = record.instruction.model_dump(mode="json", exclude={"authorisation_details"})
        return sha256_hex(canonical_json(payload))

    def _plan_from_record(self, record: PaymentRecord) -> PaymentPlan:
        instruction = record.instruction
        source_account = self.store.get_account(record.source_account_id)
        beneficiary_account = self.store.get_account(record.beneficiary_account_id)
        source_issuer = self.store.get_legal_issuer(record.source_legal_issuer_id)
        delivery_issuer = self.store.get_legal_issuer(record.delivery_legal_issuer_id)
        if not (source_account and beneficiary_account and source_issuer and delivery_issuer):
            raise ConflictError("payment references missing accounts or legal issuers")
        fx_lp = None
        fx_lp_source = None
        fx_lp_delivery = None
        if record.fx_counterparty_id:
            fx_lp = self.store.get_participant(record.fx_counterparty_id)
            fx_lp_source = (
                self.store.get_account(record.fx_counterparty_source_account_id)
                if record.fx_counterparty_source_account_id
                else None
            )
            fx_lp_delivery = (
                self.store.get_account(record.fx_counterparty_delivery_account_id)
                if record.fx_counterparty_delivery_account_id
                else None
            )
            if not (fx_lp and fx_lp_source and fx_lp_delivery):
                raise ConflictError("payment references incomplete FX liquidity accounts")
        return PaymentPlan(
            transaction_id=record.transaction_id,
            instruction=record.instruction,
            originator=self.store.get_participant(instruction.originating_corporate),  # type: ignore[arg-type]
            beneficiary=self.store.get_participant(instruction.beneficiary_corporate),  # type: ignore[arg-type]
            source_account=source_account,
            beneficiary_account=beneficiary_account,
            source_issuer=source_issuer,
            delivery_issuer=delivery_issuer,
            flow=record.flow,
            source_amount_minor=record.source_amount_minor,
            delivery_amount_minor=record.delivery_amount_minor,
            fx_lp=fx_lp,
            fx_lp_source_account=fx_lp_source,
            fx_lp_delivery_account=fx_lp_delivery,
        )

    # ---- evidence -----------------------------------------------------------

    def _attestor_identity(
        self, schema_name: str, issuer_id: str | None = None, originator_id: str | None = None
    ) -> str:
        if schema_name == "payment_instruction_validation" or schema_name == "final_payment_evidence":
            return self.config.evidence.orchestrator_identity
        if schema_name == "fx_quote_acceptance":
            if originator_id:
                return self.config.paladin.participant_identities.get(
                    originator_id, self.config.evidence.orchestrator_identity
                )
            return self.config.evidence.orchestrator_identity
        if issuer_id:
            issuer = self.store.get_legal_issuer(issuer_id)
            if issuer:
                node = self.config.paladin.identity_nodes.get(issuer.booking_centre_id)
                if node:
                    if schema_name == "booking_centre_settlement_confirmation":
                        prefix = self.config.evidence.finality_identity_prefix
                    else:
                        prefix = self.config.evidence.compliance_identity_prefix
                    return f"{prefix}@{node}"
        return self.config.evidence.orchestrator_identity

    def _attest(
        self,
        record: PaymentRecord,
        plan: PaymentPlan | None,
        *,
        schema_name: str,
        issuer_id: str,
        recipient: str,
        issuing_entity: str,
        attestor: str,
    ) -> str:
        chain: list[dict[str, Any]] = record.metadata.setdefault("evidence_chain", [])
        previous_uid = chain[-1]["uid"] if chain else None
        record_expiry = None
        att = self.evidence.attest(
            schema_name=schema_name,
            transaction_id=record.transaction_id,
            instruction_hash=record.metadata["instruction_hash"],
            issuing_entity=issuing_entity,
            attestor=attestor,
            recipient=recipient,
            policy_version=self.config.policy_version,
            expires_at=record_expiry,
            previous_uid=previous_uid,
        )
        chain.append(
            {
                "schema": schema_name,
                "uid": att.uid,
                "attestor": attestor,
                "previous_uid": previous_uid,
                "mode": att.mode,
                "tx_hash": att.tx_hash,
            }
        )
        record.metadata["evidence_chain"] = chain
        record.metadata["last_evidence_uid"] = att.uid
        self._save(record)
        self.store.add_payment_event(
            record.id,
            "payment.evidence",
            record.state,
            {"schema": schema_name, "uid": att.uid, "mode": att.mode, "previous_uid": previous_uid},
        )
        return att.uid

    def _create_pre_execution_evidence(self, record: PaymentRecord, plan: PaymentPlan) -> None:
        instruction = record.instruction
        if self.config.compliance.require_instruction_evidence:
            self._attest(
                record,
                plan,
                schema_name="payment_instruction_validation",
                issuer_id=plan.source_issuer.id,
                recipient=instruction.originating_legal_entity,
                issuing_entity=plan.source_issuer.id,
                attestor=self._attestor_identity("payment_instruction_validation"),
            )
        if self.config.compliance.require_beneficiary_evidence:
            self._attest(
                record,
                plan,
                schema_name="beneficiary_eligibility",
                issuer_id=plan.delivery_issuer.id,
                recipient=instruction.beneficiary_legal_entity,
                issuing_entity=plan.delivery_issuer.id,
                attestor=self._attestor_identity("beneficiary_eligibility", plan.delivery_issuer.id),
            )
        if self.config.compliance.require_compliance_evidence:
            self._attest(
                record,
                plan,
                schema_name="originating_compliance_approval",
                issuer_id=plan.source_issuer.id,
                recipient=instruction.originating_legal_entity,
                issuing_entity=plan.source_issuer.id,
                attestor=self._attestor_identity("originating_compliance_approval", plan.source_issuer.id),
            )

    # ---- execution ----------------------------------------------------------

    def _submit_fx(self, record: PaymentRecord, plan: PaymentPlan) -> PaymentResult:
        assert plan.fx_lp is not None
        try:
            quote = self.fx.request_quote(
                base_currency=plan.instruction.source_currency,
                quote_currency=plan.instruction.delivery_currency,
                corporate_id=plan.originator.id,
                requested_by=record.metadata["initiated_by_actor"],
                transaction_id=record.transaction_id,
            )
        except AgoraError as exc:
            self._fail(record, "fx_quote_failure", exc)
            raise
        record.quote_id = quote.id
        record.metadata["quote"] = {
            "quote_id": quote.id,
            "reference_rate": str(quote.reference_rate),
            "executable_rate": str(quote.rate),
            "fee_bps": str(quote.fee_bps),
            "fixed_fee_minor": quote.fixed_fee_minor,
            "expires_at": isoformat_utc(quote.expires_at),
            "liquidity_provider_id": quote.liquidity_provider_id,
        }
        self._transition(
            record,
            PaymentState.AWAITING_QUOTE,
            "payment.awaiting_quote",
            {"quote_id": quote.id, "expires_at": isoformat_utc(quote.expires_at)},
        )
        return PaymentResult(record, quote=quote)

    def _execute_same_currency(self, record: PaymentRecord, plan: PaymentPlan) -> None:
        try:
            receipt = self.tokens.transfer(
                plan.source_issuer.id,
                plan.source_account.account_id,
                plan.beneficiary_account.account_id,
                plan.source_amount_minor,
                record.correlation_id,
                operation_key=record.transaction_id,
            )
        except AgoraError as exc:
            self._fail(record, "token_transfer_failure", exc)
            raise
        record.metadata["token_receipts"] = [
            *record.metadata.get("token_receipts", []),
            receipt.model_dump(mode="json"),
        ]
        self._transition(
            record,
            PaymentState.TOKEN_CONFIRMED,
            "payment.token_confirmed",
            {"external_ref": receipt.external_ref, "adapter": receipt.adapter},
        )
        try:
            with self.store.transaction():
                journal, _ = self.ledger.record_transfer(
                    payment_id=record.transaction_id,
                    correlation_id=record.correlation_id,
                    issuer_id=plan.source_issuer.id,
                    source_account_id=plan.source_account.account_id,
                    destination_account_id=plan.beneficiary_account.account_id,
                    amount_minor=plan.source_amount_minor,
                    reference=record.instruction.payment_reference,
                    event_type="PAYMENT",
                    external_ref=receipt.external_ref,
                    transaction_id=record.transaction_id,
                )
                record.metadata["journals"] = [
                    *record.metadata.get("journals", []),
                    journal,
                ]
                self._save(record)
        except AgoraError as exc:
            self._fail(record, "booking_failure", exc)
            raise
        self._transition(
            record,
            PaymentState.BOOKED,
            "payment.booked",
            {
                "booking_centres": [plan.source_issuer.booking_centre_id],
                "journals": record.metadata.get("journals", []),
            },
        )
        self._finalize_and_settle(record)

    def _book_fx_legs(self, record: PaymentRecord, plan: PaymentPlan, external_ref: str) -> None:
        try:
            with self.store.transaction():
                journal_source, _ = self.ledger.record_transfer(
                    payment_id=record.transaction_id,
                    correlation_id=record.correlation_id,
                    issuer_id=plan.source_issuer.id,
                    source_account_id=plan.source_account.account_id,
                    destination_account_id=plan.fx_lp_source_account.account_id,  # type: ignore[union-attr]
                    amount_minor=plan.source_amount_minor,
                    reference=record.instruction.payment_reference,
                    event_type="FX_LEG_SOURCE",
                    external_ref=external_ref,
                    transaction_id=record.transaction_id,
                )
                assert record.delivery_amount_minor is not None
                journal_delivery, _ = self.ledger.record_transfer(
                    payment_id=record.transaction_id,
                    correlation_id=record.correlation_id,
                    issuer_id=plan.delivery_issuer.id,
                    source_account_id=plan.fx_lp_delivery_account.account_id,  # type: ignore[union-attr]
                    destination_account_id=plan.beneficiary_account.account_id,
                    amount_minor=record.delivery_amount_minor,
                    reference=record.instruction.payment_reference,
                    event_type="FX_LEG_DELIVERY",
                    external_ref=external_ref,
                    transaction_id=record.transaction_id,
                )
                record.metadata["journals"] = [
                    *record.metadata.get("journals", []),
                    journal_source,
                    journal_delivery,
                ]
                self._save(record)
        except AgoraError as exc:
            self._fail(record, "booking_failure", exc)
            raise

    def _finalize_and_settle(self, record: PaymentRecord) -> None:
        expected = record.metadata.get("expected_issuers", [])
        summary = self.finality.finality_summary(record.transaction_id)
        for issuer_id in expected:
            issuer = self.store.get_legal_issuer(issuer_id)
            if not issuer:
                continue
            if issuer.auto_finality:
                # The booking centre's own policy is applied here; the orchestrator does not
                # create finality itself.
                self.finality.confirm_finality(record.transaction_id, issuer_id)
        summary = self.finality.finality_summary(record.transaction_id)
        all_final = bool(expected) and all(
            summary["issuers"].get(issuer_id, {}).get("all_final", False) for issuer_id in expected
        )
        if all_final:
            if record.state is not PaymentState.SETTLED:
                self._transition(
                    record,
                    PaymentState.SETTLED,
                    "payment.settled",
                    {
                        "finality": summary,
                        "finality_kind": "BOOKING_CENTRE_FINALITY_IN_POC",
                        "legal_discharge": "NOT_ASSESSED_IN_POC",
                    },
                )
            self._complete_payment_evidence(record)
        else:
            if record.state is PaymentState.BOOKED:
                self.store.add_payment_event(
                    record.id,
                    "payment.awaiting_manual_finality",
                    record.state,
                    {
                        "expected_issuers": expected,
                        "missing": [
                            issuer_id
                            for issuer_id in expected
                            if not summary["issuers"].get(issuer_id, {}).get("all_final", False)
                        ],
                    },
                )
        self._run_reconciliation(record)

    def _complete_payment_evidence(self, record: PaymentRecord) -> None:
        """Attach evidence after finality; evidence never creates finality."""
        try:
            expected = record.metadata.get("expected_issuers", [])
            chain: list[dict[str, Any]] = record.metadata.setdefault("evidence_chain", [])
            settlement_evidence = record.metadata.setdefault("settlement_evidence", {})
            instruction = record.instruction
            for issuer_id in expected:
                if issuer_id in settlement_evidence:
                    continue
                issuer = self.store.get_legal_issuer(issuer_id)
                if not issuer:
                    continue
                attestor = self._attestor_identity("booking_centre_settlement_confirmation", issuer_id)
                previous_uid = chain[-1]["uid"] if chain else None
                att = self.evidence.attest(
                    schema_name="booking_centre_settlement_confirmation",
                    transaction_id=record.transaction_id,
                    instruction_hash=record.metadata["instruction_hash"],
                    issuing_entity=issuer_id,
                    attestor=attestor,
                    recipient=instruction.originating_legal_entity,
                    policy_version=self.config.policy_version,
                    previous_uid=previous_uid,
                )
                chain.append(
                    {
                        "schema": "booking_centre_settlement_confirmation",
                        "uid": att.uid,
                        "attestor": attestor,
                        "previous_uid": previous_uid,
                        "mode": att.mode,
                        "tx_hash": att.tx_hash,
                        "legal_issuer_id": issuer_id,
                    }
                )
                settlement_evidence[issuer_id] = att.uid
                for confirmation in self.store.get_confirmations(record.transaction_id):
                    if (
                        confirmation.legal_issuer_id == issuer_id
                        and confirmation.settlement_status is BookingStatus.FINAL
                    ):
                        confirmation.evidence_reference = att.uid
                        self.store.save_confirmation(record.transaction_id, confirmation)
                self._save(record)
            chain = record.metadata.setdefault("evidence_chain", [])
            if "final_evidence_uid" not in record.metadata:
                previous_uid = chain[-1]["uid"] if chain else None
                attestor = self._attestor_identity("final_payment_evidence")
                att = self.evidence.attest(
                    schema_name="final_payment_evidence",
                    transaction_id=record.transaction_id,
                    instruction_hash=record.metadata["instruction_hash"],
                    issuing_entity="AGORA-ORCHESTRATOR",
                    attestor=attestor,
                    recipient=instruction.beneficiary_legal_entity,
                    policy_version=self.config.policy_version,
                    previous_uid=previous_uid,
                )
                chain.append(
                    {
                        "schema": "final_payment_evidence",
                        "uid": att.uid,
                        "attestor": attestor,
                        "previous_uid": previous_uid,
                        "mode": att.mode,
                        "tx_hash": att.tx_hash,
                    }
                )
                record.metadata["final_evidence_uid"] = att.uid
                self._save(record)
        except AgoraError as exc:
            record.metadata["evidence_errors"] = [
                *record.metadata.get("evidence_errors", []),
                {"stage": "post_settlement", "error": exc.as_dict()},
            ]
            self._save(record)
            self.store.add_payment_event(
                record.id, "payment.final_evidence_failed", record.state, {"error": exc.as_dict()}
            )

    def _run_reconciliation(self, record: PaymentRecord) -> None:
        if self.reconciler is None:
            return
        try:
            result = self.reconciler.reconcile_payment(record)
            record.metadata["last_reconciliation"] = {
                "status": result.get("status"),
                "run_id": result.get("id") or result.get("run_id"),
                "finding_count": result.get("finding_count", 0),
            }
            self._save(record)
        except Exception as exc:  # pragma: no cover - defensive boundary
            self.store.add_payment_event(
                record.id, "payment.reconciliation_failed", record.state, {"error": str(exc)}
            )

    # ---- state and helper methods -------------------------------------------

    def _save(self, record: PaymentRecord) -> None:
        record.updated_at = self.clock()
        self.store.save_payment(record)

    def _transition(
        self,
        record: PaymentRecord,
        state: PaymentState,
        event_type: str,
        details: dict[str, Any],
    ) -> None:
        record.state = state
        self._save(record)
        self.store.add_payment_event(record.id, event_type, state, details)
        self.store.add_audit(
            record.metadata.get("initiated_by_actor"),
            event_type,
            record.id,
            {"state": state.value, "transaction_id": record.transaction_id},
        )

    def _reject(self, record: PaymentRecord, event_type: str, details: dict[str, Any]) -> None:
        record.state = PaymentState.REJECTED
        self._save(record)
        self.store.add_payment_event(record.id, event_type, PaymentState.REJECTED, details)
        self.store.add_audit(record.metadata.get("initiated_by_actor"), event_type, record.id, details)

    def _fail(
        self,
        record: PaymentRecord,
        stage: str,
        exc: Exception,
        **extra: Any,
    ) -> None:
        record.state = PaymentState.FAILED
        record.rejection_reason = f"{stage}: {exc}"
        self._save(record)
        self.store.add_payment_event(
            record.id,
            "payment.failed",
            PaymentState.FAILED,
            {
                "stage": stage,
                "error": exc.as_dict() if isinstance(exc, AgoraError) else {"message": str(exc)},
                **extra,
            },
        )
        self.store.add_audit(
            record.metadata.get("initiated_by_actor"),
            "payment.failed",
            record.id,
            {"stage": stage, "error": str(exc), **extra},
        )
        if isinstance(exc, AgoraError) and exc.details is not None:
            exc.details.update({"payment_id": record.id, "stage": stage})
        self._run_reconciliation(record)

    def _assert_duplicate_matches(self, existing: PaymentRecord, actor_id: str, business_hash: str) -> None:
        if existing.metadata.get("initiated_by_actor") != actor_id:
            raise ConflictError(
                "transaction id already exists for a different actor",
                details={"transaction_id": existing.transaction_id, "payment_id": existing.id},
            )
        if existing.metadata.get("business_hash") != business_hash:
            raise ConflictError(
                "transaction id already exists with different instruction content",
                details={"transaction_id": existing.transaction_id, "payment_id": existing.id},
            )

    def _replay_result(self, record: PaymentRecord) -> PaymentResult:
        quote = self.get_quote_for_payment(record) if record.quote_id else None
        return PaymentResult(record, quote=quote, replayed=True)

    def _idempotency_replay(self, *, scope: str, key: str, request_hash: str) -> dict[str, Any] | None:
        existing = self.store.get_idempotency(scope, key)
        if not existing:
            return None
        if existing["request_hash"] != request_hash:
            raise ConflictError(
                "idempotency key was already used with different request content",
                details={"scope": scope, "idempotency_key": key},
            )
        return existing["response"]

    @staticmethod
    def _scope(base: str, actor_id: str) -> str:
        return f"{base}:{actor_id}"

    def _plan_summary(self, plan: PaymentPlan) -> dict[str, Any]:
        return {
            "flow": plan.flow.value,
            "source_issuer_id": plan.source_issuer.id,
            "delivery_issuer_id": plan.delivery_issuer.id,
            "source_account_id": plan.source_account.account_id,
            "beneficiary_account_id": plan.beneficiary_account.account_id,
            "source_amount_minor": plan.source_amount_minor,
            "source_booking_centre_id": plan.source_issuer.booking_centre_id,
            "delivery_booking_centre_id": plan.delivery_issuer.booking_centre_id,
            "fx_liquidity_provider_id": plan.fx_lp.id if plan.fx_lp else None,
        }
