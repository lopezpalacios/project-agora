"""Configuration loading and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agora.models import Account, Actor, FundNav, LegalIssuer, MoneyMarketFund, Participant


class ComplianceConfig(BaseModel):
    policy_version: str
    max_single_payment_minor: int
    require_compliance_evidence: bool = True
    require_beneficiary_evidence: bool = True
    require_instruction_evidence: bool = True


class OracleConfig(BaseModel):
    max_age_seconds: int = 60
    fx_pairs: list[list[str]] = Field(default_factory=list)
    reference_rates: dict[str, str] = Field(default_factory=dict)
    market_instruments: list[str] = Field(default_factory=list)
    market_data: dict[str, str] = Field(default_factory=dict)


class FundConfig(BaseModel):
    id: str
    name: str
    currency: str
    isin: str
    nav: str
    valuation_timestamp: str


class FxConfig(BaseModel):
    liquidity_provider_id: str
    quote_ttl_seconds: int = 30
    fee_bps: str = "0"
    fixed_fee_minor: int = 0


class PaladinNodeConfig(BaseModel):
    name: str
    http_url: str
    ws_url: str
    besu_http_url: str
    besu_ws_url: str


class EvidenceConfig(BaseModel):
    orchestrator_identity: str = "orchestrator@node4"
    compliance_identity_prefix: str = "compliance"
    finality_identity_prefix: str = "finality"


class PaladinConfig(BaseModel):
    nodes: list[PaladinNodeConfig] = Field(default_factory=list)
    identity_nodes: dict[str, str] = Field(default_factory=dict)
    issuer_identities: dict[str, str] = Field(default_factory=dict)
    participant_identities: dict[str, str] = Field(default_factory=dict)


class AgoraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: str
    policy_version: str
    participants: list[Participant]
    legal_issuers: list[LegalIssuer]
    accounts: list[Account] = Field(default_factory=list)
    actors: list[Actor] = Field(default_factory=list)
    compliance: ComplianceConfig
    oracle: OracleConfig
    fund: FundConfig
    fx: FxConfig
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    paladin: PaladinConfig = Field(default_factory=PaladinConfig)

    def fund_model(self) -> MoneyMarketFund:
        f = self.fund
        return MoneyMarketFund(
            id=f.id,
            name=f.name,
            currency=f.currency,
            isin=f.isin,
        )

    def initial_nav(self) -> FundNav:
        from datetime import datetime

        return FundNav(
            fund_id=self.fund.id,
            nav=self.fund.nav,  # type: ignore[arg-type]
            valuation_timestamp=datetime.fromisoformat(self.fund.valuation_timestamp.replace("Z", "+00:00")),
            source="synthetic-config",
        )


class ConfigError(ValueError):
    pass


def load_config(path: str | Path | None = None) -> AgoraConfig:
    if path is None:
        path = Path(__file__).resolve().parent.parent / "config" / "local.json"
    p = Path(path)
    try:
        raw: Any = json.loads(p.read_text())
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration not found: {p}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"configuration is not valid JSON: {p}: {exc}") from exc
    try:
        config = AgoraConfig.model_validate(raw)
    except Exception as exc:
        raise ConfigError(f"invalid configuration: {exc}") from exc
    _cross_validate(config)
    return config


def _cross_validate(config: AgoraConfig) -> None:
    participant_ids = {p.id for p in config.participants}
    issuer_ids = {i.id for i in config.legal_issuers}
    account_ids = {a.account_id for a in config.accounts}
    booking_ids = {p.id for p in config.participants if p.type.value == "booking_centre"}

    if len(participant_ids) != len(config.participants):
        raise ConfigError("duplicate participant id")
    if len(issuer_ids) != len(config.legal_issuers):
        raise ConfigError("duplicate legal issuer id")
    if len(account_ids) != len(config.accounts):
        raise ConfigError("duplicate account id")

    for issuer in config.legal_issuers:
        if issuer.booking_centre_id not in booking_ids:
            raise ConfigError(f"{issuer.id}: unknown booking centre {issuer.booking_centre_id}")
        if issuer.booking_centre_id not in issuer.issuance_permissions:
            raise ConfigError(f"{issuer.id}: booking centre lacks issuance permission")
        if issuer.booking_centre_id not in issuer.redemption_permissions:
            raise ConfigError(f"{issuer.id}: booking centre lacks redemption permission")
        for holder in issuer.permitted_holder_ids:
            if holder not in participant_ids:
                raise ConfigError(f"{issuer.id}: unknown permitted holder {holder}")
        if issuer.currency.value != _issuer_booking_currency(config, issuer.booking_centre_id):
            raise ConfigError(f"{issuer.id}: currency does not match booking centre currency")

    for account in config.accounts:
        if account.participant_id not in participant_ids:
            raise ConfigError(f"{account.account_id}: unknown participant")
        if account.legal_issuer_id not in issuer_ids:
            raise ConfigError(f"{account.account_id}: unknown legal issuer")
        issuer = next(i for i in config.legal_issuers if i.id == account.legal_issuer_id)
        if issuer.currency != account.currency:
            raise ConfigError(f"{account.account_id}: currency does not match issuer")
        if account.participant_id not in issuer.permitted_holder_ids:
            raise ConfigError(f"{account.account_id}: holder is not permitted by issuer")

    actor_ids = {a.id for a in config.actors}
    if len(actor_ids) != len(config.actors):
        raise ConfigError("duplicate actor id")
    for actor in config.actors:
        if actor.participant_id not in participant_ids:
            raise ConfigError(f"{actor.id}: unknown participant")

    if config.fx.liquidity_provider_id not in participant_ids:
        raise ConfigError("unknown FX liquidity provider")


def _issuer_booking_currency(config: AgoraConfig, booking_centre_id: str) -> str:
    participant = next(p for p in config.participants if p.id == booking_centre_id)
    if len(participant.permitted_currencies) != 1:
        raise ConfigError(f"{booking_centre_id}: booking centre must have exactly one currency")
    return participant.permitted_currencies[0].value
