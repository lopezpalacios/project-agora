"""Institutional money-market fund subscriptions and redemptions.

Fund units are a separate liability ledger from bank deposit tokens. In this PoC they
are recorded in SQLite, not issued as Noto tokens; on-chain fund-unit tokenisation is a
PROPOSED extension. Cash moves between the investor's deposit account and the fund's
deposit account at the same legal issuer, so the bank deposit token remains a claim on
that issuer.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

from agora.adapters.token import TokenNetwork
from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.errors import ConflictError, InsufficientBalance, NotFoundError, ValidationError
from agora.finality import FinalityService
from agora.ids import canonical_json, isoformat_utc, new_id, sha256_hex, utcnow
from agora.ledger import BankLedger
from agora.models import AccountStatus
from agora.money import quantize_minor
from agora.oracle import NAV_DATASET, OracleService
from agora.store import Store

UNIT_QUANTUM = Decimal("0.000001")


class FundService:
    def __init__(
        self,
        *,
        store: Store,
        config: AgoraConfig,
        auth: AuthService,
        tokens: TokenNetwork,
        ledger: BankLedger,
        finality: FinalityService,
        oracle: OracleService,
    ):
        self.store = store
        self.config = config
        self.auth = auth
        self.tokens = tokens
        self.ledger = ledger
        self.finality = finality
        self.oracle = oracle

    # ---- fund data ----------------------------------------------------------

    def _fund(self, fund_id: str):
        fund = self.config.fund_model()
        if fund_id != fund.id:
            raise NotFoundError(f"unknown fund: {fund_id}")
        return fund

    def nav(self, fund_id: str) -> dict[str, Any]:
        fund = self._fund(fund_id)
        latest = self.oracle.latest(NAV_DATASET, fund.id)
        if latest is None:
            raise ValidationError(f"no NAV available for fund {fund_id}")
        observation, age = latest
        if observation.value <= 0:
            raise ValidationError("fund NAV must be positive")
        if not self.oracle.verify_signature(observation):
            raise ValidationError("fund NAV signature is invalid")
        return {
            "fund_id": fund.id,
            "name": fund.name,
            "currency": fund.currency.value,
            "isin": fund.isin,
            "nav": str(observation.value),
            "valuation_timestamp": isoformat_utc(observation.observed_at),
            "source": observation.source,
            "provenance": observation.provenance,
            "age_seconds": age,
            "stale": age > self.oracle.max_age_seconds,
            "signature": observation.signature,
            "kind": "SYNTHETIC_FUND_NAV",
        }

    def _cash_account(
        self, account_id: str, requested_by_actor: str, expected_participant: str | None = None
    ):
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError(f"unknown account: {account_id}")
        if expected_participant and account.participant_id != expected_participant:
            raise ValidationError("account does not belong to the expected participant")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError("account is not active")
        issuer = self.store.get_legal_issuer(account.legal_issuer_id)
        if not issuer:
            raise ValidationError("account issuer is missing")
        return account, issuer

    def _fund_cash_account(self, currency: str, issuer_id: str):
        account_id = f"ACC-FUND-AM-{currency}"
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError("fund cash account is not configured")
        if account.legal_issuer_id != issuer_id:
            raise ValidationError("fund cash account is at a different legal issuer")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError("fund cash account is not active")
        return account

    # ---- units --------------------------------------------------------------

    def _positions(self, participant_id: str | None = None) -> list[dict[str, Any]]:
        if participant_id:
            rows = self.store.query_all(
                "SELECT fund_id,participant_id,units,updated_at FROM fund_positions WHERE participant_id=?",
                (participant_id,),
            )
        else:
            rows = self.store.query_all(
                "SELECT fund_id,participant_id,units,updated_at FROM fund_positions ORDER BY participant_id"
            )
        return [
            {
                "fund_id": row["fund_id"],
                "participant_id": row["participant_id"],
                "units": row["units"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def positions(self, participant_id: str | None = None) -> list[dict[str, Any]]:
        return self._positions(participant_id)

    def _units_of(self, fund_id: str, participant_id: str) -> Decimal:
        row = self.store.query_one(
            "SELECT units FROM fund_positions WHERE fund_id=? AND participant_id=?",
            (fund_id, participant_id),
        )
        return Decimal(row["units"]) if row else Decimal("0")

    def _set_units(self, fund_id: str, participant_id: str, units: Decimal) -> None:
        units = units.quantize(UNIT_QUANTUM, rounding=ROUND_HALF_UP)
        if units < 0:
            raise ValidationError("fund units cannot become negative")
        self.store.execute(
            "INSERT INTO fund_positions(fund_id,participant_id,units,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(fund_id,participant_id) DO UPDATE SET units=excluded.units,updated_at=excluded.updated_at",
            (fund_id, participant_id, str(units), isoformat_utc(utcnow())),
        )

    # ---- idempotency --------------------------------------------------------

    def _request_hash(self, **parts: Any) -> str:
        return sha256_hex(canonical_json(parts))

    def _idempotent_replay(self, scope: str, key: str | None, request_hash: str) -> dict[str, Any] | None:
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
                "a previous fund operation is in progress or failed and requires reconciliation",
                details={"status": response.get("status"), "transaction_id": response.get("transaction_id")},
            )
        response["idempotent_replay"] = True
        return response

    # ---- cash and units -----------------------------------------------------

    def subscribe(
        self,
        *,
        actor_id: str,
        fund_id: str,
        cash_account_id: str,
        amount_minor: int,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        actor = self.auth.require(actor_id, "fund.subscribe")
        fund = self._fund(fund_id)
        account, issuer = self._cash_account(
            cash_account_id, actor_id, expected_participant=actor.participant_id
        )
        if account.currency.value != fund.currency.value:
            raise ValidationError(
                "only subscriptions in the fund's base currency are supported; convert first"
            )
        if amount_minor <= 0:
            raise ValidationError("subscription amount must be positive")
        nav = Decimal(self.nav(fund_id)["nav"])
        units = (Decimal(amount_minor) / Decimal("100") / nav).quantize(UNIT_QUANTUM, rounding=ROUND_DOWN)
        if units <= 0:
            raise ValidationError("subscription amount is too small to issue one unit quantum")
        fund_cash = self._fund_cash_account(fund.currency.value, issuer.id)
        request_hash = self._request_hash(
            actor=actor_id,
            fund_id=fund_id,
            cash_account_id=cash_account_id,
            amount_minor=amount_minor,
            kind="subscribe",
        )
        scope = f"fund.subscribe:{actor_id}"
        replay = self._idempotent_replay(scope, idempotency_key, request_hash)
        if replay:
            return replay
        transaction_id = new_id("FUNDSUB")
        if idempotency_key:
            self.store.put_idempotency(
                scope,
                idempotency_key,
                request_hash,
                202,
                {"status": "IN_PROGRESS", "transaction_id": transaction_id},
            )
        try:
            available = self.tokens.available_balance(account.account_id)
            if available < amount_minor:
                raise InsufficientBalance(
                    "insufficient available deposit balance for fund subscription",
                    details={
                        "account_id": account.account_id,
                        "available_minor": available,
                        "required_minor": amount_minor,
                    },
                )
            receipt = self.tokens.transfer(
                issuer.id,
                account.account_id,
                fund_cash.account_id,
                amount_minor,
                transaction_id,
                operation_key=transaction_id,
            )
            journal, _ = self.ledger.record_transfer(
                payment_id=transaction_id,
                correlation_id=transaction_id,
                issuer_id=issuer.id,
                source_account_id=account.account_id,
                destination_account_id=fund_cash.account_id,
                amount_minor=amount_minor,
                reference=f"MMF subscription {fund_id}",
                event_type="FUND_SUBSCRIPTION",
                external_ref=receipt.external_ref,
                transaction_id=transaction_id,
            )
            finality = self._finality_for(transaction_id, issuer.id)
            new_units = self._units_of(fund_id, actor.participant_id) + units
            self._set_units(fund_id, actor.participant_id, new_units)
            event_id = new_id("FUNDEVT")
            payload = {
                "actor_id": actor_id,
                "fund_id": fund_id,
                "transaction_id": transaction_id,
                "units": str(units),
                "nav": str(nav),
                "receipt": receipt.model_dump(mode="json"),
                "journal": journal,
            }
            self._event(
                event_id=event_id,
                fund_id=fund_id,
                participant_id=actor.participant_id,
                event_type="SUBSCRIPTION",
                cash_account_id=account.account_id,
                cash_amount_minor=amount_minor,
                units=str(units),
                nav=str(nav),
                payload=payload,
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
            raise
        result = {
            "status": "COMPLETED",
            "operation": "SUBSCRIPTION",
            "transaction_id": transaction_id,
            "fund_id": fund_id,
            "participant_id": actor.participant_id,
            "cash_account_id": account.account_id,
            "fund_cash_account_id": fund_cash.account_id,
            "cash_amount_minor": amount_minor,
            "currency": issuer.currency.value,
            "units": str(units),
            "units_after": str(new_units),
            "nav": str(nav),
            "fund_event_id": event_id,
            "token_receipt": receipt.model_dump(mode="json"),
            "journal": journal,
            "finality": finality,
            "idempotent_replay": False,
        }
        if idempotency_key:
            self.store.put_idempotency(scope, idempotency_key, request_hash, 202, result)
        self.store.add_audit(actor_id, "fund.subscribe", transaction_id, payload)
        return result

    def redeem(
        self,
        *,
        actor_id: str,
        fund_id: str,
        cash_account_id: str,
        units: str | Decimal,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        actor = self.auth.require(actor_id, "fund.subscribe")
        fund = self._fund(fund_id)
        account, issuer = self._cash_account(
            cash_account_id, actor_id, expected_participant=actor.participant_id
        )
        if account.currency.value != fund.currency.value:
            raise ValidationError("only redemptions in the fund's base currency are supported")
        try:
            units_decimal = units if isinstance(units, Decimal) else Decimal(str(units))
        except Exception as exc:
            raise ValidationError("invalid units amount") from exc
        if units_decimal <= 0 or units_decimal != units_decimal.quantize(UNIT_QUANTUM):
            raise ValidationError("units must be positive with at most 6 decimal places")
        nav = Decimal(self.nav(fund_id)["nav"])
        cash_minor = quantize_minor(units_decimal * nav, fund.currency)
        if cash_minor <= 0:
            raise ValidationError("redemption would produce a zero cash amount")
        fund_cash = self._fund_cash_account(fund.currency.value, issuer.id)
        held = self._units_of(fund_id, actor.participant_id)
        if units_decimal > held:
            raise InsufficientBalance(
                "insufficient fund units",
                details={"held_units": str(held), "requested_units": str(units_decimal)},
            )
        request_hash = self._request_hash(
            actor=actor_id,
            fund_id=fund_id,
            cash_account_id=cash_account_id,
            units=str(units_decimal),
            kind="redeem",
        )
        scope = f"fund.redeem:{actor_id}"
        replay = self._idempotent_replay(scope, idempotency_key, request_hash)
        if replay:
            return replay
        transaction_id = new_id("FUNDRED")
        if idempotency_key:
            self.store.put_idempotency(
                scope,
                idempotency_key,
                request_hash,
                202,
                {"status": "IN_PROGRESS", "transaction_id": transaction_id},
            )
        try:
            liquidity = self.tokens.available_balance(fund_cash.account_id)
            if liquidity < cash_minor:
                raise InsufficientBalance(
                    "fund cash account does not have enough liquidity for redemption",
                    details={
                        "fund_cash_account_id": fund_cash.account_id,
                        "available_minor": liquidity,
                        "required_minor": cash_minor,
                    },
                )
            receipt = self.tokens.transfer(
                issuer.id,
                fund_cash.account_id,
                account.account_id,
                cash_minor,
                transaction_id,
                operation_key=transaction_id,
            )
            journal, _ = self.ledger.record_transfer(
                payment_id=transaction_id,
                correlation_id=transaction_id,
                issuer_id=issuer.id,
                source_account_id=fund_cash.account_id,
                destination_account_id=account.account_id,
                amount_minor=cash_minor,
                reference=f"MMF redemption {fund_id}",
                event_type="FUND_REDEMPTION",
                external_ref=receipt.external_ref,
                transaction_id=transaction_id,
            )
            finality = self._finality_for(transaction_id, issuer.id)
            new_units = held - units_decimal
            self._set_units(fund_id, actor.participant_id, new_units)
            event_id = new_id("FUNDEVT")
            payload = {
                "actor_id": actor_id,
                "fund_id": fund_id,
                "transaction_id": transaction_id,
                "units": str(units_decimal),
                "nav": str(nav),
                "receipt": receipt.model_dump(mode="json"),
                "journal": journal,
            }
            self._event(
                event_id=event_id,
                fund_id=fund_id,
                participant_id=actor.participant_id,
                event_type="REDEMPTION",
                cash_account_id=account.account_id,
                cash_amount_minor=cash_minor,
                units=str(units_decimal),
                nav=str(nav),
                payload=payload,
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
            raise
        result = {
            "status": "COMPLETED",
            "operation": "REDEMPTION",
            "transaction_id": transaction_id,
            "fund_id": fund_id,
            "participant_id": actor.participant_id,
            "cash_account_id": account.account_id,
            "fund_cash_account_id": fund_cash.account_id,
            "cash_amount_minor": cash_minor,
            "currency": issuer.currency.value,
            "units": str(units_decimal),
            "units_after": str(new_units),
            "nav": str(nav),
            "fund_event_id": event_id,
            "token_receipt": receipt.model_dump(mode="json"),
            "journal": journal,
            "finality": finality,
            "idempotent_replay": False,
        }
        if idempotency_key:
            self.store.put_idempotency(scope, idempotency_key, request_hash, 202, result)
        self.store.add_audit(actor_id, "fund.redeem", transaction_id, payload)
        return result

    def _finality_for(self, transaction_id: str, issuer_id: str) -> dict[str, Any]:
        issuer = self.store.get_legal_issuer(issuer_id)
        if issuer and issuer.auto_finality:
            self.finality.confirm_finality(transaction_id, issuer_id)
        return self.finality.finality_summary(transaction_id)

    def _event(
        self,
        *,
        event_id: str,
        fund_id: str,
        participant_id: str,
        event_type: str,
        cash_account_id: str,
        cash_amount_minor: int,
        units: str,
        nav: str,
        payload: dict[str, Any],
    ) -> None:
        self.store.execute(
            "INSERT INTO fund_events(id,fund_id,participant_id,event_type,cash_account_id,cash_amount_minor,"
            "units,nav,state,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                event_id,
                fund_id,
                participant_id,
                event_type,
                cash_account_id,
                cash_amount_minor,
                units,
                nav,
                "COMPLETED",
                canonical_json(payload),
                isoformat_utc(utcnow()),
            ),
        )

    def events(self, fund_id: str) -> list[dict[str, Any]]:
        import json

        rows = self.store.query_all(
            "SELECT * FROM fund_events WHERE fund_id=? ORDER BY created_at", (fund_id,)
        )
        return [
            {
                "id": row["id"],
                "fund_id": row["fund_id"],
                "participant_id": row["participant_id"],
                "event_type": row["event_type"],
                "cash_account_id": row["cash_account_id"],
                "cash_amount_minor": row["cash_amount_minor"],
                "units": row["units"],
                "nav": row["nav"],
                "state": row["state"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def unit_reconciliation(self, fund_id: str) -> dict[str, Any]:
        """Check that positions equal the net units in the fund event ledger."""
        positions = sum(
            (Decimal(p["units"]) for p in self._positions() if p["fund_id"] == fund_id), Decimal("0")
        )
        events = self.events(fund_id)
        issued = sum((Decimal(e["units"]) for e in events if e["event_type"] == "SUBSCRIPTION"), Decimal("0"))
        redeemed = sum((Decimal(e["units"]) for e in events if e["event_type"] == "REDEMPTION"), Decimal("0"))
        expected = issued - redeemed
        return {
            "fund_id": fund_id,
            "positions_units": str(positions),
            "events_net_units": str(expected),
            "matched": positions == expected,
        }
