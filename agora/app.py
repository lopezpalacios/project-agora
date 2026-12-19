"""Composition root for the Project Agora control plane."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agora.adapters.bridge import ChainBridgeClient
from agora.adapters.eas import EASAttestationBackend
from agora.adapters.paladin import PaladinNotoAdapter
from agora.adapters.token import SimulatedNotoAdapter, TokenNetwork
from agora.auth import AuthService
from agora.compliance import ComplianceService
from agora.config import AgoraConfig, load_config
from agora.deposits import DepositService
from agora.evidence import EvidenceBackend, EvidenceService
from agora.finality import FinalityService
from agora.fund import FundService
from agora.fx import FXService
from agora.iso20022 import ISO20022Service
from agora.ledger import BankLedger
from agora.oracle import OracleService
from agora.payments import PaymentOrchestrator
from agora.reconciliation import ReconciliationService
from agora.store import Store
from agora.treasury import TreasuryService


@dataclass
class AgoraApp:
    config: AgoraConfig
    store: Store
    auth: AuthService
    tokens: TokenNetwork
    ledger: BankLedger
    finality: FinalityService
    evidence: EvidenceService
    oracle: OracleService
    fx: FXService
    compliance: ComplianceService
    payments: PaymentOrchestrator
    deposits: DepositService
    reconciliation: ReconciliationService
    iso: Any | None = None
    fund: Any | None = None
    treasury: Any | None = None
    cross_network: Any | None = None

    def issue_token(self, actor_id: str) -> str:
        return self.auth.issue_token(actor_id)

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "environment": self.config.environment,
            "token_adapter": self.tokens.name,
            "atomic_pvp": self.tokens.supports_atomic_pvp,
            "evidence_backend": self.evidence.mode,
            "payments": len(self.store.list_payments()),
            "participants": len(self.store.list_participants()),
            "legal_issuers": len(self.store.list_legal_issuers()),
        }

    def close(self) -> None:
        self.store.close()


def create_app(
    *,
    config_path: str | Path | None = None,
    db_path: str | Path = ":memory:",
    token_adapter: TokenNetwork | None = None,
    evidence_backend: EvidenceBackend | None = None,
    oracle_key_path: str | Path | None = None,
) -> AgoraApp:
    config = load_config(config_path)
    store = Store(db_path)
    store.seed(config)
    auth = AuthService(store)
    ledger = BankLedger(store)
    finality = FinalityService(store, auth)
    bridge: ChainBridgeClient | None = None
    token_kind = os.environ.get("AGORA_TOKEN_ADAPTER", "simulated").lower()
    if token_adapter is None and token_kind == "paladin":
        bridge = ChainBridgeClient()
        token_adapter = PaladinNotoAdapter(store, config, bridge)
    if evidence_backend is None and os.environ.get("AGORA_EVIDENCE_BACKEND", "local").lower() == "eas":
        bridge = bridge or ChainBridgeClient()
        evidence_backend = EASAttestationBackend(
            store, bridge, admin_identity=config.evidence.orchestrator_identity
        )
    evidence = EvidenceService(store, auth, evidence_backend)
    iso = ISO20022Service(store=store)
    oracle = OracleService(store, config, key_path=oracle_key_path)
    fx = FXService(store, config, oracle, auth)
    compliance = ComplianceService(store, config, auth)
    tokens: TokenNetwork = token_adapter or SimulatedNotoAdapter(store)
    payments = PaymentOrchestrator(
        store=store,
        config=config,
        auth=auth,
        tokens=tokens,
        ledger=ledger,
        evidence=evidence,
        compliance=compliance,
        fx=fx,
        finality=finality,
    )
    deposits = DepositService(
        store=store,
        config=config,
        auth=auth,
        tokens=tokens,
        ledger=ledger,
        finality=finality,
    )
    reconciliation = ReconciliationService(
        store=store,
        config=config,
        auth=auth,
        tokens=tokens,
        ledger=ledger,
        finality=finality,
        evidence=evidence,
    )
    fund = FundService(
        store=store,
        config=config,
        auth=auth,
        tokens=tokens,
        ledger=ledger,
        finality=finality,
        oracle=oracle,
    )
    treasury = TreasuryService(store=store, config=config, auth=auth, tokens=tokens)
    payments.reconciler = reconciliation
    return AgoraApp(
        config=config,
        store=store,
        auth=auth,
        tokens=tokens,
        ledger=ledger,
        finality=finality,
        evidence=evidence,
        oracle=oracle,
        fx=fx,
        compliance=compliance,
        payments=payments,
        deposits=deposits,
        reconciliation=reconciliation,
        iso=iso,
        fund=fund,
        treasury=treasury,
    )
