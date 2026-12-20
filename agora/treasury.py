"""Corporate treasury cash forecasting and liquidity policy."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from agora.adapters.token import TokenNetwork
from agora.auth import AuthService
from agora.config import AgoraConfig
from agora.errors import NotFoundError, PermissionDenied, ValidationError
from agora.ids import new_id, utcnow
from agora.models import Currency, ParticipantType
from agora.store import Store


class TreasuryService:
    def __init__(self, *, store: Store, config: AgoraConfig, auth: AuthService, tokens: TokenNetwork):
        self.store = store
        self.config = config
        self.auth = auth
        self.tokens = tokens

    def _participant(self, participant_id: str):
        participant = self.store.get_participant(participant_id)
        if not participant:
            raise NotFoundError(f"unknown participant: {participant_id}")
        return participant

    def _authorize_manage(self, actor_id: str, participant_id: str) -> None:
        actor = self.auth.require_actor(actor_id)
        if actor.status != "ACTIVE" or actor.participant_id != participant_id:
            raise PermissionDenied("only an actor representing this participant may manage treasury data")
        participant = self._participant(participant_id)
        if participant.type is not ParticipantType.CORPORATE:
            raise PermissionDenied("treasury management is restricted to corporate participants in this PoC")

    def _authorize_read(self, actor, participant_id: str) -> None:
        if actor.participant_id != participant_id and not any(
            role in actor.roles for role in ("audit.read", "reconciliation.run")
        ):
            raise PermissionDenied("actor is not entitled to this participant's treasury snapshot")

    @staticmethod
    def _normalize_due_date(value: str) -> str:
        try:
            if len(value) == 10:
                dt = datetime.fromisoformat(value + "T00:00:00+00:00")
            else:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError("due_date must be an ISO 8601 date or timestamp") from exc
        if dt.tzinfo is None:
            raise ValidationError("due_date must include a timezone offset")
        return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")

    def add_forecast(
        self,
        *,
        actor_id: str,
        participant_id: str,
        direction: str,
        currency: str,
        amount_minor: int,
        due_date: str,
        description: str,
    ) -> dict[str, Any]:
        self._authorize_manage(actor_id, participant_id)
        if direction not in {"PAYMENT", "RECEIPT"}:
            raise ValidationError("direction must be PAYMENT or RECEIPT")
        Currency(currency)
        if amount_minor <= 0:
            raise ValidationError("forecast amount must be positive")
        if not description or len(description) > 140:
            raise ValidationError("description is required and must be at most 140 characters")
        normalized_due = self._normalize_due_date(due_date)
        forecast_id = new_id("FCST")
        now = utcnow()
        self.store.execute(
            "INSERT INTO treasury_forecasts(id,participant_id,direction,currency,amount_minor,due_date,description,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                forecast_id,
                participant_id,
                direction,
                currency,
                amount_minor,
                normalized_due,
                description,
                "OPEN",
                now.isoformat().replace("+00:00", "Z"),
            ),
        )
        self.store.add_audit(
            actor_id, "treasury.forecast.add", forecast_id, {"participant_id": participant_id}
        )
        return {
            "id": forecast_id,
            "participant_id": participant_id,
            "direction": direction,
            "currency": currency,
            "amount_minor": amount_minor,
            "due_date": normalized_due,
            "description": description,
            "status": "OPEN",
            "created_at": now.isoformat().replace("+00:00", "Z"),
        }

    def close_forecast(self, *, actor_id: str, participant_id: str, forecast_id: str) -> dict[str, Any]:
        self._authorize_manage(actor_id, participant_id)
        row = self.store.query_one("SELECT * FROM treasury_forecasts WHERE id=?", (forecast_id,))
        if not row or row["participant_id"] != participant_id:
            raise NotFoundError(f"unknown forecast: {forecast_id}")
        self.store.execute("UPDATE treasury_forecasts SET status='CLOSED' WHERE id=?", (forecast_id,))
        return {"id": forecast_id, "status": "CLOSED"}

    def list_forecasts(self, participant_id: str) -> list[dict[str, Any]]:
        rows = self.store.query_all(
            "SELECT * FROM treasury_forecasts WHERE participant_id=? ORDER BY due_date", (participant_id,)
        )
        return [dict(row) for row in rows]

    def set_policy(
        self,
        *,
        actor_id: str,
        participant_id: str,
        currency: str,
        min_reserve_minor: int,
        max_fund_investment_minor: int,
        fund_redemption_days: int = 0,
    ) -> dict[str, Any]:
        self._authorize_manage(actor_id, participant_id)
        Currency(currency)
        if min_reserve_minor < 0 or max_fund_investment_minor < 0 or fund_redemption_days < 0:
            raise ValidationError("treasury policy amounts/days cannot be negative")
        now = utcnow().isoformat().replace("+00:00", "Z")
        self.store.execute(
            "INSERT INTO treasury_policies(participant_id,currency,min_reserve_minor,max_fund_investment_minor,"
            "fund_redemption_days,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(participant_id,currency) "
            "DO UPDATE SET min_reserve_minor=excluded.min_reserve_minor, "
            "max_fund_investment_minor=excluded.max_fund_investment_minor, "
            "fund_redemption_days=excluded.fund_redemption_days, updated_at=excluded.updated_at",
            (
                participant_id,
                currency,
                min_reserve_minor,
                max_fund_investment_minor,
                fund_redemption_days,
                now,
            ),
        )
        self.store.add_audit(actor_id, "treasury.policy.set", f"{participant_id}:{currency}", {})
        return self.get_policy(participant_id, currency)

    def get_policy(self, participant_id: str, currency: str) -> dict[str, Any]:
        row = self.store.query_one(
            "SELECT * FROM treasury_policies WHERE participant_id=? AND currency=?",
            (participant_id, currency),
        )
        if not row:
            return {
                "participant_id": participant_id,
                "currency": currency,
                "min_reserve_minor": 0,
                "max_fund_investment_minor": 0,
                "fund_redemption_days": 0,
            }
        return {
            "participant_id": row["participant_id"],
            "currency": row["currency"],
            "min_reserve_minor": row["min_reserve_minor"],
            "max_fund_investment_minor": row["max_fund_investment_minor"],
            "fund_redemption_days": row["fund_redemption_days"],
            "updated_at": row["updated_at"],
        }

    def snapshot(self, participant_id: str) -> dict[str, Any]:
        self._participant(participant_id)
        accounts = [a for a in self.store.list_accounts(participant_id) if a.status.value == "ACTIVE"]
        available: dict[str, int] = {}
        locked: dict[str, int] = {}
        for account in accounts:
            currency = account.currency.value
            available[currency] = available.get(currency, 0) + self.tokens.available_balance(
                account.account_id
            )
            locked[currency] = locked.get(currency, 0) + self.tokens.locked_balance(account.account_id)
        forecasts = self.list_forecasts(participant_id)
        policy_rows = self.store.query_all(
            "SELECT currency FROM treasury_policies WHERE participant_id=?", (participant_id,)
        )
        currencies = (
            set(available) | {f["currency"] for f in forecasts} | {row["currency"] for row in policy_rows}
        )
        details: dict[str, Any] = {}
        for currency in sorted(currencies):
            cash = available.get(currency, 0)
            open_forecasts = [f for f in forecasts if f["currency"] == currency and f["status"] == "OPEN"]
            receipts = sum(f["amount_minor"] for f in open_forecasts if f["direction"] == "RECEIPT")
            payments = sum(f["amount_minor"] for f in open_forecasts if f["direction"] == "PAYMENT")
            policy = self.get_policy(participant_id, currency)
            reserve = policy["min_reserve_minor"]
            projected = cash + receipts - payments
            eligible_surplus = max(0, projected - reserve)
            investable = min(eligible_surplus, policy["max_fund_investment_minor"])
            details[currency] = {
                "available_cash_minor": cash,
                "locked_deposit_minor": locked.get(currency, 0),
                "forecast_receipts_minor": receipts,
                "forecast_payments_minor": payments,
                "projected_cash_minor": projected,
                "currency_exposure_minor": projected,
                "min_liquidity_reserve_minor": reserve,
                "eligible_surplus_cash_minor": eligible_surplus,
                "max_fund_investment_minor": policy["max_fund_investment_minor"],
                "investable_into_mmf_minor": investable,
                "fund_redemption_days": policy["fund_redemption_days"],
            }
        return {
            "participant_id": participant_id,
            "as_of": utcnow().isoformat().replace("+00:00", "Z"),
            "currencies": details,
            "forecasts": forecasts,
            "fund_positions": [
                dict(row)
                for row in self.store.query_all(
                    "SELECT fund_id,units,updated_at FROM fund_positions WHERE participant_id=?",
                    (participant_id,),
                )
            ],
            "note": (
                "PoC cash-management projection derived from simulated/real token balances and stored "
                "synthetic forecasts. Not a bank forecast or investment recommendation."
            ),
        }
