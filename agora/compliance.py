"""Deterministic PoC compliance checks and manual deny-list overrides.

These checks are synthetic policy examples. They are not a sanctions-screening product
and do not establish that a real regulatory control has been performed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.errors import PermissionDenied
from agora.ids import isoformat_utc, utcnow
from agora.planning import PaymentPlan
from agora.store import Store


@dataclass
class ComplianceDecision:
    approved: bool
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)
    policy_version: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "reasons": self.reasons,
            "checks": self.checks,
            "policy_version": self.policy_version,
        }


class ComplianceService:
    def __init__(self, store: Store, config: AgoraConfig, auth: AuthService):
        self.store = store
        self.config = config
        self.auth = auth

    def _override(self, subject_type: str, subject_id: str) -> bool:
        row = self.store.query_one(
            "SELECT blocked FROM compliance_overrides WHERE subject_type=? AND subject_id=?",
            (subject_type, subject_id),
        )
        return bool(row and row["blocked"])

    def _blocked(self, plan: PaymentPlan) -> list[dict[str, str]]:
        hits: list[dict[str, str]] = []
        candidates = [
            ("participant", plan.originator.id),
            ("participant", plan.beneficiary.id),
            ("legal_entity", plan.originator.legal_entity_id),
            ("legal_entity", plan.beneficiary.legal_entity_id),
        ]
        for subject_type, subject_id in candidates:
            if self._override(subject_type, subject_id):
                hits.append(
                    {"subject_type": subject_type, "subject_id": subject_id, "reason": "manual_block"}
                )
        return hits

    def evaluate(self, plan: PaymentPlan) -> ComplianceDecision:
        reasons: list[str] = []
        checks: dict[str, Any] = {}

        blocked = self._blocked(plan)
        checks["deny_list"] = {"hit": bool(blocked), "subjects": blocked}
        if blocked:
            reasons.append("counterparty matched a configured deny-list override")

        source_limit = self.config.compliance.max_single_payment_minor
        checks["global_payment_limit_minor"] = source_limit
        checks["source_amount_minor"] = plan.source_amount_minor
        if plan.source_amount_minor > source_limit:
            reasons.append("source amount exceeds the global compliance limit")

        issuer_limit = plan.source_issuer.transaction_limit_minor
        checks["source_issuer_limit_minor"] = issuer_limit
        if issuer_limit is not None and plan.source_amount_minor > issuer_limit:
            reasons.append("source amount exceeds the source legal issuer transaction limit")

        delivery_limit = plan.delivery_issuer.transaction_limit_minor
        checks["delivery_issuer_limit_minor"] = delivery_limit
        if plan.flow.value == "FX" and plan.delivery_amount_minor is None:
            checks["delivery_limit_evaluation"] = "deferred_until_quote"
        elif delivery_limit is not None and plan.delivery_amount_minor is not None:
            if plan.delivery_amount_minor > delivery_limit:
                reasons.append("delivery amount exceeds the delivery legal issuer transaction limit")

        checks["originator_permitted_source_currency"] = (
            plan.instruction.source_currency in plan.originator.permitted_currencies
        )
        checks["beneficiary_permitted_delivery_currency"] = (
            plan.instruction.delivery_currency in plan.beneficiary.permitted_currencies
        )
        checks["source_issuer_active"] = plan.source_issuer.status.value == "ACTIVE"
        checks["delivery_issuer_active"] = plan.delivery_issuer.status.value == "ACTIVE"
        checks["source_holder_permitted"] = plan.originator.id in plan.source_issuer.permitted_holder_ids
        checks["beneficiary_holder_permitted"] = (
            plan.beneficiary.id in plan.delivery_issuer.permitted_holder_ids
        )
        for name, value in (
            ("originator_permitted_source_currency", checks["originator_permitted_source_currency"]),
            ("beneficiary_permitted_delivery_currency", checks["beneficiary_permitted_delivery_currency"]),
            ("source_issuer_active", checks["source_issuer_active"]),
            ("delivery_issuer_active", checks["delivery_issuer_active"]),
            ("source_holder_permitted", checks["source_holder_permitted"]),
            ("beneficiary_holder_permitted", checks["beneficiary_holder_permitted"]),
        ):
            if not value:
                reasons.append(f"eligibility check failed: {name}")

        checks["aml_policy_engine"] = "SYNTHETIC_DETERMINISTIC_POC"
        return ComplianceDecision(
            approved=not reasons,
            reasons=reasons,
            checks=checks,
            policy_version=self.config.compliance.policy_version,
        )

    def block_party(
        self,
        actor_id: str,
        *,
        subject_type: str,
        subject_id: str,
        reason: str,
        blocked: bool = True,
    ) -> None:
        actor = self.auth.require_actor(actor_id)
        if not any(role.startswith("compliance.approve:") for role in actor.roles):
            raise PermissionDenied("actor lacks a compliance approval role")
        self.store.execute(
            "INSERT INTO compliance_overrides(subject_type,subject_id,blocked,reason,updated_at) "
            "VALUES(?,?,?,?,?) ON CONFLICT(subject_type,subject_id) DO UPDATE SET "
            "blocked=excluded.blocked,reason=excluded.reason,updated_at=excluded.updated_at",
            (subject_type, subject_id, int(blocked), reason, isoformat_utc(utcnow())),
        )
        self.store.add_audit(
            actor_id,
            "compliance.override",
            f"{subject_type}:{subject_id}",
            {"blocked": blocked, "reason": reason},
        )

    def list_overrides(self) -> list[dict[str, Any]]:
        rows = self.store.query_all("SELECT * FROM compliance_overrides ORDER BY subject_type, subject_id")
        return [dict(row) for row in rows]
