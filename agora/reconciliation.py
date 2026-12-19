"""Reconciliation engine: control plane, token adapter and booking ledger comparison."""

from __future__ import annotations

import json
from typing import Any

from agora.adapters.token import TokenNetwork
from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.evidence import EvidenceService
from agora.finality import FinalityService
from agora.ids import isoformat_utc, new_id, utcnow
from agora.ledger import BankLedger
from agora.models import (
    PaymentFlow,
    PaymentRecord,
    PaymentState,
    ReconciliationFinding,
    ReconciliationRun,
    ReconciliationStatus,
)
from agora.store import Store


class ReconciliationService:
    def __init__(
        self,
        *,
        store: Store,
        config: AgoraConfig,
        auth: AuthService,
        tokens: TokenNetwork,
        ledger: BankLedger,
        finality: FinalityService,
        evidence: EvidenceService,
        delayed_after_seconds: int = 300,
    ):
        self.store = store
        self.config = config
        self.auth = auth
        self.tokens = tokens
        self.ledger = ledger
        self.finality = finality
        self.evidence = evidence
        self.delayed_after_seconds = delayed_after_seconds

    # ---- public API ---------------------------------------------------------

    def run_full(self, actor_id: str) -> dict[str, Any]:
        self.auth.require(actor_id, "reconciliation.run")
        run_id = new_id("RUN")
        findings: list[ReconciliationFinding] = []
        account_count = 0
        issuer_count = 0

        for account in self.store.list_accounts():
            account_count += 1
            findings.extend(self._check_account(account.account_id, run_id))
        for issuer in self.store.list_legal_issuers():
            issuer_count += 1
            findings.extend(self._check_issuer(issuer.id, run_id))
        for payment in self.store.list_payments():
            findings.extend(self._check_payment(payment, run_id))
        findings.extend(self._check_unmatched(run_id))
        findings.extend(self._check_iso_messages(run_id))
        return self._save_run(
            run_id,
            findings,
            scope="FULL",
            transaction_count=len(self.store.list_payments()),
            extra={
                "accounts": account_count,
                "issuers": issuer_count,
                "payments": len(self.store.list_payments()),
            },
        )

    def reconcile_payment(self, payment: PaymentRecord) -> dict[str, Any]:
        run_id = new_id("RUN")
        findings: list[ReconciliationFinding] = []
        findings.extend(self._check_payment(payment, run_id))
        for account_id in {
            payment.source_account_id,
            payment.beneficiary_account_id,
            payment.fx_counterparty_source_account_id,
            payment.fx_counterparty_delivery_account_id,
        }:
            if account_id:
                findings.extend(self._check_account(account_id, run_id))
        return self._save_run(
            run_id,
            findings,
            scope="TRANSACTION",
            transaction_count=1,
            extra={"payment_id": payment.id, "transaction_id": payment.transaction_id},
        )

    def get_run(self, run_id: str) -> dict[str, Any]:
        row = self.store.query_one("SELECT payload_json FROM reconciliation_runs WHERE id=?", (run_id,))
        if not row:
            from agora.errors import NotFoundError

            raise NotFoundError(f"unknown reconciliation run: {run_id}")
        run = json.loads(row["payload_json"])
        findings = self.store.query_all(
            "SELECT payload_json FROM reconciliation_findings WHERE run_id=? ORDER BY id", (run_id,)
        )
        run["findings"] = [json.loads(f["payload_json"]) for f in findings]
        return run

    def list_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.store.query_all(
            "SELECT payload_json FROM reconciliation_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [json.loads(r["payload_json"]) for r in rows]

    # ---- saving findings ----------------------------------------------------

    def _finding(
        self,
        run_id: str,
        *,
        check: str,
        status: ReconciliationStatus,
        detail: str,
        transaction_id: str | None = None,
        expected: Any = None,
        actual: Any = None,
    ) -> ReconciliationFinding:
        return ReconciliationFinding(
            run_id=run_id,
            transaction_id=transaction_id,
            check=check,
            status=status,
            expected=expected,
            actual=actual,
            detail=detail,
        )

    def _save_run(
        self,
        run_id: str,
        findings: list[ReconciliationFinding],
        *,
        scope: str,
        transaction_count: int = 0,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if any(f.status is ReconciliationStatus.MISMATCH for f in findings):
            status = ReconciliationStatus.MISMATCH
        elif any(f.status is ReconciliationStatus.INCOMPLETE for f in findings):
            status = ReconciliationStatus.INCOMPLETE
        else:
            status = ReconciliationStatus.MATCHED
        completed_at = utcnow()
        run = ReconciliationRun(
            id=run_id,
            completed_at=completed_at,
            status=status,
            transaction_count=transaction_count,
            finding_count=len(findings),
        )
        payload = run.model_dump(mode="json")
        payload.update({"scope": scope, "token_adapter": self.tokens.name, **(extra or {})})
        with self.store.transaction():
            self.store.execute(
                "INSERT INTO reconciliation_runs(id,status,payload_json,created_at) VALUES(?,?,?,?)",
                (
                    run_id,
                    status.value,
                    json.dumps(payload, sort_keys=True, default=str),
                    isoformat_utc(run.started_at),
                ),
            )
            for finding in findings:
                self.store.execute(
                    "INSERT INTO reconciliation_findings(id,run_id,transaction_id,payload_json,created_at) "
                    "VALUES(?,?,?,?,?)",
                    (
                        finding.id,
                        run_id,
                        finding.transaction_id,
                        finding.model_dump_json(),
                        isoformat_utc(completed_at),
                    ),
                )
        return {**payload, "findings": [f.model_dump(mode="json") for f in findings]}

    # ---- account and issuer checks -----------------------------------------

    def _check_account(self, account_id: str, run_id: str) -> list[ReconciliationFinding]:
        account = self.store.get_account(account_id)
        if not account:
            return []
        try:
            available = self.tokens.available_balance(account_id)
            locked = self.tokens.locked_balance(account_id)
        except Exception as exc:
            return [
                self._finding(
                    run_id,
                    check="token_balance_query",
                    status=ReconciliationStatus.INCOMPLETE,
                    detail=f"unable to query token adapter: {exc}",
                    expected={"account_id": account_id},
                    actual=None,
                )
            ]
        bank = self.ledger.deposit_balance(account_id)
        expected = available + locked
        if bank != expected:
            return [
                self._finding(
                    run_id,
                    check="account_deposit_vs_token_position",
                    status=ReconciliationStatus.MISMATCH,
                    detail=(
                        f"account {account_id}: booking-centre deposit balance {bank} does not equal "
                        f"token position {expected} (available {available} + locked {locked})"
                    ),
                    expected=bank,
                    actual={
                        "available_minor": available,
                        "locked_minor": locked,
                        "token_position_minor": expected,
                    },
                )
            ]
        return []

    def _check_issuer(self, issuer_id: str, run_id: str) -> list[ReconciliationFinding]:
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            return []
        try:
            supply = self.tokens.supply(issuer_id)
        except Exception as exc:
            return [
                self._finding(
                    run_id,
                    check="token_supply_query",
                    status=ReconciliationStatus.INCOMPLETE,
                    detail=f"unable to query token supply: {exc}",
                    expected={"issuer_id": issuer_id},
                    actual=None,
                )
            ]
        bank_total = self.ledger.total_deposit_liability(issuer_id)
        positions = 0
        for account in self.store.list_accounts():
            if account.legal_issuer_id == issuer_id:
                positions += self.tokens.available_balance(account.account_id) + self.tokens.locked_balance(
                    account.account_id
                )
        findings: list[ReconciliationFinding] = []
        if supply != bank_total or supply != positions:
            findings.append(
                self._finding(
                    run_id,
                    check="noto_supply_vs_bank_liability",
                    status=ReconciliationStatus.MISMATCH,
                    detail=(
                        f"issuer {issuer_id}: token supply {supply}, bank deposit liability {bank_total}, "
                        f"sum of known token positions {positions}"
                    ),
                    expected={"token_supply_minor": supply},
                    actual={
                        "bank_deposit_liability_minor": bank_total,
                        "sum_token_positions_minor": positions,
                    },
                )
            )
        return findings

    # ---- transaction checks -------------------------------------------------

    def _expected_legs(self, payment: PaymentRecord) -> list[dict[str, Any]]:
        if payment.flow is PaymentFlow.FX:
            return [
                {
                    "issuer_id": payment.source_legal_issuer_id,
                    "source_account_id": payment.source_account_id,
                    "destination_account_id": payment.fx_counterparty_source_account_id,
                    "amount_minor": payment.source_amount_minor,
                    "event_type": "FX_LEG_SOURCE",
                },
                {
                    "issuer_id": payment.delivery_legal_issuer_id,
                    "source_account_id": payment.fx_counterparty_delivery_account_id,
                    "destination_account_id": payment.beneficiary_account_id,
                    "amount_minor": payment.delivery_amount_minor,
                    "event_type": "FX_LEG_DELIVERY",
                },
            ]
        return [
            {
                "issuer_id": payment.source_legal_issuer_id,
                "source_account_id": payment.source_account_id,
                "destination_account_id": payment.beneficiary_account_id,
                "amount_minor": payment.source_amount_minor,
                "event_type": "PAYMENT",
            }
        ]

    def _check_payment(self, payment: PaymentRecord, run_id: str) -> list[ReconciliationFinding]:
        findings: list[ReconciliationFinding] = []
        txid = payment.transaction_id
        # Finality consistency.
        confirmations = self.store.get_confirmations(txid)
        summary = self.finality.finality_summary(txid)
        expected = set(payment.metadata.get("expected_issuers", []))
        missing_issuers = [issuer for issuer in expected if issuer not in summary["issuers"]]
        if missing_issuers and payment.state in {
            PaymentState.TOKEN_CONFIRMED,
            PaymentState.BOOKED,
            PaymentState.SETTLED,
        }:
            findings.append(
                self._finding(
                    run_id,
                    check="missing_booking_record",
                    status=ReconciliationStatus.MISMATCH,
                    detail=f"missing booking confirmation for issuers {missing_issuers}",
                    transaction_id=txid,
                    expected=sorted(expected),
                    actual=sorted(summary["issuers"].keys()),
                )
            )
        if payment.state is PaymentState.SETTLED and not summary.get("all_final", False):
            findings.append(
                self._finding(
                    run_id,
                    check="settled_without_booking_finality",
                    status=ReconciliationStatus.MISMATCH,
                    detail="payment is SETTLED while at least one booking confirmation is not FINAL",
                    transaction_id=txid,
                )
            )
        if payment.state is PaymentState.BOOKED and summary.get("all_final", False):
            findings.append(
                self._finding(
                    run_id,
                    check="finality_not_applied",
                    status=ReconciliationStatus.MISMATCH,
                    detail="all booking confirmations are FINAL but payment is still BOOKED",
                    transaction_id=txid,
                )
            )

        journals = self.ledger.journals(txid)
        token_ops = []
        expected_legs = self._expected_legs(payment)
        # Only payments that got past evidence should have token or bank records.
        should_have_records = payment.state in {
            PaymentState.TOKEN_CONFIRMED,
            PaymentState.BOOKED,
            PaymentState.SETTLED,
        }
        if should_have_records:
            if len(journals) < len(expected_legs):
                if payment.flow is PaymentFlow.FX and len(journals) == 1:
                    findings.append(
                        self._finding(
                            run_id,
                            check="partial_fx_settlement",
                            status=ReconciliationStatus.MISMATCH,
                            detail="FX payment has only one booked currency leg",
                            transaction_id=txid,
                            expected=expected_legs,
                            actual=journals,
                        )
                    )
                else:
                    findings.append(
                        self._finding(
                            run_id,
                            check="missing_booking_record",
                            status=ReconciliationStatus.MISMATCH,
                            detail=f"expected {len(expected_legs)} bank journals, found {len(journals)}",
                            transaction_id=txid,
                            expected=len(expected_legs),
                            actual=len(journals),
                        )
                    )
            if len(journals) > len(expected_legs):
                findings.append(
                    self._finding(
                        run_id,
                        check="duplicate_record",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"expected {len(expected_legs)} bank journals, found {len(journals)}",
                        transaction_id=txid,
                        expected=len(expected_legs),
                        actual=len(journals),
                    )
                )
            # Compare each expected leg to a matching journal.
            journal_by_event = {j["event_type"]: j for j in journals}
            for leg in expected_legs:
                journal = journal_by_event.get(leg["event_type"])
                if not journal:
                    continue
                expected_debit = f"DEPOSIT:{leg['source_account_id']}"
                expected_credit = f"DEPOSIT:{leg['destination_account_id']}"
                if (
                    journal["legal_issuer_id"] != leg["issuer_id"]
                    or journal["amount_minor"] != leg["amount_minor"]
                    or journal["debit_account"] != expected_debit
                    or journal["credit_account"] != expected_credit
                ):
                    findings.append(
                        self._finding(
                            run_id,
                            check="incorrect_amount_or_leg",
                            status=ReconciliationStatus.MISMATCH,
                            detail=f"journal {journal['id']} does not match expected {leg['event_type']} leg",
                            transaction_id=txid,
                            expected=leg,
                            actual=journal,
                        )
                    )
            # Token operations should mirror both legs.
            token_ops = self.store.query_all(
                "SELECT * FROM token_operations WHERE correlation_id=? ORDER BY created_at", (txid,)
            )
            successful_ops = [dict(op) for op in token_ops if op["status"] == "CONFIRMED"]
            if len(successful_ops) < len(expected_legs):
                findings.append(
                    self._finding(
                        run_id,
                        check="missing_token_operation",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"expected {len(expected_legs)} confirmed token operations, found {len(successful_ops)}",
                        transaction_id=txid,
                    )
                )
            if len(successful_ops) > len(expected_legs):
                findings.append(
                    self._finding(
                        run_id,
                        check="duplicate_token_operation",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"expected {len(expected_legs)} confirmed token operations, found {len(successful_ops)}",
                        transaction_id=txid,
                    )
                )
            for leg in expected_legs:
                matching = [
                    op
                    for op in successful_ops
                    if op["legal_issuer_id"] == leg["issuer_id"]
                    and op["amount_minor"] == leg["amount_minor"]
                    and op["source_account_id"] == leg["source_account_id"]
                    and op["destination_account_id"] == leg["destination_account_id"]
                ]
                if not matching:
                    findings.append(
                        self._finding(
                            run_id,
                            check="token_leg_mismatch",
                            status=ReconciliationStatus.MISMATCH,
                            detail=f"no confirmed token operation matches expected {leg['event_type']} leg",
                            transaction_id=txid,
                            expected=leg,
                            actual=successful_ops,
                        )
                    )
        # Confirmations for every journal should exist (debit and credit).
        journals_by_id = {j["id"] for j in journals}
        confirmation_journals: dict[str, int] = {}
        for c in confirmations:
            confirmation_journals[c.journal_id] = confirmation_journals.get(c.journal_id, 0) + 1
        for journal_id in journals_by_id:
            count = confirmation_journals.get(journal_id, 0)
            if count < 2:
                findings.append(
                    self._finding(
                        run_id,
                        check="missing_booking_record",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"journal {journal_id} has {count} confirmations; expected debit and credit",
                        transaction_id=txid,
                    )
                )
            elif count > 2:
                findings.append(
                    self._finding(
                        run_id,
                        check="duplicate_record",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"journal {journal_id} has {count} confirmations; expected at most two",
                        transaction_id=txid,
                    )
                )
        if payment.state in {PaymentState.REJECTED} and (token_ops or journals):
            findings.append(
                self._finding(
                    run_id,
                    check="rejected_transaction_moved_funds",
                    status=ReconciliationStatus.MISMATCH,
                    detail="rejected payment has token operations or bank journals",
                    transaction_id=txid,
                    actual={"journals": len(journals), "token_operations": len(token_ops)},
                )
            )
        if payment.state in {PaymentState.FAILED} and (token_ops or journals):
            findings.append(
                self._finding(
                    run_id,
                    check="failed_transaction_requires_reconciliation",
                    status=ReconciliationStatus.INCOMPLETE,
                    detail="failed payment has token operations or bank journals; investigate and reconcile",
                    transaction_id=txid,
                    actual={"journals": len(journals), "token_operations": len(token_ops)},
                )
            )
        # Delayed or missing finality.
        if payment.state is PaymentState.BOOKED:
            all_auto = all(
                (issuer := self.store.get_legal_issuer(i)) is not None and issuer.auto_finality
                for i in expected
            )
            age = (utcnow() - payment.updated_at).total_seconds()
            if all_auto or age > self.delayed_after_seconds:
                findings.append(
                    self._finding(
                        run_id,
                        check="delayed_confirmation",
                        status=ReconciliationStatus.INCOMPLETE,
                        detail=(
                            f"payment is BOOKED for {age:.0f}s without booking-centre finality"
                            + (" (issuer auto-finality is enabled)" if all_auto else "")
                        ),
                        transaction_id=txid,
                        expected="FINAL",
                        actual="BOOKED",
                    )
                )
        findings.extend(self._check_payment_evidence(payment, run_id, confirmations))
        return findings

    def _check_payment_evidence(
        self,
        payment: PaymentRecord,
        run_id: str,
        confirmations: list,
    ) -> list[ReconciliationFinding]:
        findings: list[ReconciliationFinding] = []
        chain = payment.metadata.get("evidence_chain", [])
        schemas = [e["schema"] for e in chain]
        for required in (
            "payment_instruction_validation",
            "beneficiary_eligibility",
            "originating_compliance_approval",
        ):
            if not self._schema_required(required):
                continue
            if payment.state in {PaymentState.TOKEN_CONFIRMED, PaymentState.BOOKED, PaymentState.SETTLED}:
                if required not in schemas:
                    findings.append(
                        self._finding(
                            run_id,
                            check="required_evidence_missing",
                            status=ReconciliationStatus.INCOMPLETE,
                            detail=f"required evidence {required} is missing before token execution",
                            transaction_id=payment.transaction_id,
                        )
                    )
        if payment.flow is PaymentFlow.FX and self._schema_required("fx_quote_acceptance"):
            if payment.state in {
                PaymentState.TOKEN_CONFIRMED,
                PaymentState.BOOKED,
                PaymentState.SETTLED,
            } and ("fx_quote_acceptance" not in schemas):
                findings.append(
                    self._finding(
                        run_id,
                        check="required_evidence_missing",
                        status=ReconciliationStatus.INCOMPLETE,
                        detail="FX quote acceptance evidence is missing",
                        transaction_id=payment.transaction_id,
                    )
                )
        if payment.state is PaymentState.SETTLED and "final_payment_evidence" not in schemas:
            findings.append(
                self._finding(
                    run_id,
                    check="final_evidence_missing",
                    status=ReconciliationStatus.INCOMPLETE,
                    detail="final payment evidence is missing after settlement",
                    transaction_id=payment.transaction_id,
                )
            )
        for item in chain:
            uid = item.get("uid")
            if not uid:
                continue
            try:
                verification = self.evidence.verify(uid)
            except Exception as exc:
                findings.append(
                    self._finding(
                        run_id,
                        check="evidence_verification",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"evidence {uid} could not be verified: {exc}",
                        transaction_id=payment.transaction_id,
                    )
                )
                continue
            if not verification.get("valid"):
                findings.append(
                    self._finding(
                        run_id,
                        check="invalid_or_revoked_evidence",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"evidence {uid} is invalid: {verification.get('reasons')}",
                        transaction_id=payment.transaction_id,
                        expected="valid",
                        actual=verification.get("reasons"),
                    )
                )
        # Settlement confirmation evidence should reference each final confirmation.
        settlement = payment.metadata.get("settlement_evidence", {})
        for issuer_id, expected_uid in settlement.items():
            for confirmation in confirmations:
                if (
                    confirmation.legal_issuer_id == issuer_id
                    and confirmation.settlement_status is not None
                    and confirmation.settlement_status.value == "FINAL"
                    and confirmation.evidence_reference
                    and confirmation.evidence_reference != expected_uid
                ):
                    findings.append(
                        self._finding(
                            run_id,
                            check="confirmation_evidence_mismatch",
                            status=ReconciliationStatus.MISMATCH,
                            detail="confirmation evidence reference does not match settlement evidence",
                            transaction_id=payment.transaction_id,
                        )
                    )
                    break
        return findings

    def _schema_required(self, schema: str) -> bool:
        if schema == "payment_instruction_validation":
            return self.config.compliance.require_instruction_evidence
        if schema == "beneficiary_eligibility":
            return self.config.compliance.require_beneficiary_evidence
        if schema == "originating_compliance_approval":
            return self.config.compliance.require_compliance_evidence
        return True

    def _check_unmatched(self, run_id: str) -> list[ReconciliationFinding]:
        findings: list[ReconciliationFinding] = []
        rows = self.store.query_all(
            "SELECT o.correlation_id, o.id, o.operation, o.legal_issuer_id, o.amount_minor, o.status "
            "FROM token_operations o "
            "LEFT JOIN payments p ON p.transaction_id=o.correlation_id "
            "LEFT JOIN bank_journals j ON j.payment_id=o.correlation_id "
            "WHERE p.id IS NULL AND j.id IS NULL"
        )
        for row in rows:
            findings.append(
                self._finding(
                    run_id,
                    check="unmatched_token_operation",
                    status=ReconciliationStatus.MISMATCH,
                    detail=(
                        f"token operation {row['id']} for correlation {row['correlation_id']} has no booking "
                        "journal or payment record"
                    ),
                    transaction_id=row["correlation_id"],
                    actual=dict(row),
                )
            )
        # A journal must have its debit and credit confirmations.
        rows = self.store.query_all(
            "SELECT j.id FROM bank_journals j LEFT JOIN booking_confirmations c ON c.journal_id=j.id "
            "GROUP BY j.id HAVING COUNT(c.id) <> 2"
        )
        for row in rows:
            findings.append(
                self._finding(
                    run_id,
                    check="booking_confirmation_completeness",
                    status=ReconciliationStatus.MISMATCH,
                    detail=f"journal {row['id']} does not have exactly two booking confirmations",
                )
            )
        return findings

    def _check_iso_messages(self, run_id: str) -> list[ReconciliationFinding]:
        findings: list[ReconciliationFinding] = []
        rows = self.store.query_all("SELECT id,transaction_id,status,msg_type FROM iso_messages")
        for row in rows:
            if row["status"] in {"FAILED", "REJECTED"}:
                findings.append(
                    self._finding(
                        run_id,
                        check="iso20022_lifecycle",
                        status=ReconciliationStatus.MISMATCH,
                        detail=f"ISO 20022 message {row['id']} ended in state {row['status']}",
                        transaction_id=row["transaction_id"],
                        actual={
                            "message_id": row["id"],
                            "msg_type": row["msg_type"],
                            "status": row["status"],
                        },
                    )
                )
        return findings
