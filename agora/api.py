"""HTTP API for the Agora control plane.

All mutating operations require a bearer token issued by the local CLI bootstrap.
The API binds to localhost by default; it is not a production banking interface.
"""

from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agora.app import AgoraApp
from agora.errors import AgoraError, AuthenticationError, NotFoundError, PermissionDenied
from agora.models import (
    Actor,
    Currency,
    FXQuote,
    PaymentInstruction,
    PaymentRecord,
)
from agora.money import Money


class DepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: str
    account_id: str
    amount: str = Field(description="Exact major-unit decimal string, e.g. '100000.00'")
    reference: str = Field(min_length=1, max_length=140)


class DepositFinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: str
    issuer_id: str


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_currency: Currency
    quote_currency: Currency
    corporate_id: str
    transaction_id: str | None = None
    ttl_seconds: int | None = None


class QuoteAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = None


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issuer_id: str


class EvidenceVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str


class EvidenceRevokeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uid: str


class ReconciliationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str = "FULL"


class ISOMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    xml: str
    direction: str = "INBOUND"
    expected_type: str | None = None


class FundSubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cash_account_id: str
    amount: str = Field(description="Exact fund-currency major-unit decimal string")


class FundRedeemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cash_account_id: str
    units: str


class TreasuryForecastRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: str
    currency: str
    amount: str = Field(description="Exact major-unit decimal string")
    due_date: str
    description: str


class TreasuryPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: str
    min_reserve_minor: int = 0
    max_fund_investment_minor: int = 0
    fund_redemption_days: int = 0


def _auth_header(authorization: str | None) -> Actor:
    if not authorization:
        raise AuthenticationError("Authorization header is required")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise AuthenticationError("Authorization must use the Bearer scheme")
    return token  # type: ignore[return-value]


def create_api(app: AgoraApp) -> FastAPI:
    api = FastAPI(
        title="Project Agora Control Plane",
        version="0.1.0",
        description=(
            "Synthetic institutional tokenised deposit network. No real customer funds, "
            "banking systems or legal payment discharge are connected."
        ),
    )

    @api.exception_handler(AgoraError)
    async def agora_error_handler(_request: Request, exc: AgoraError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={"error": exc.as_dict()})

    @api.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "REQUEST_VALIDATION_ERROR",
                    "message": "request failed request-model validation",
                    "details": {"errors": jsonable_errors(exc.errors())},
                }
            },
        )

    def current_actor(authorization: Annotated[str | None, Header()] = None) -> Actor:
        token = _auth_header(authorization)
        assert isinstance(token, str)
        return app.auth.authenticate(token)

    def _can_view_payment(actor: Actor, payment: PaymentRecord) -> bool:
        if any(role in actor.roles for role in ("audit.read", "reconciliation.run")):
            return True
        if actor.participant_id in {
            payment.instruction.originating_corporate,
            payment.instruction.beneficiary_corporate,
        }:
            return True
        issuer_ids = {payment.source_legal_issuer_id, payment.delivery_legal_issuer_id}
        return any(role.endswith(f":{issuer_id}") for role in actor.roles for issuer_id in issuer_ids)

    def _visible_payment(payment_id: str, actor: Actor) -> PaymentRecord:
        payment = app.payments.get_payment(payment_id)
        if not _can_view_payment(actor, payment):
            raise PermissionDenied("actor is not entitled to view this payment")
        return payment

    def _quote_view(quote: FXQuote | None, source_minor: int | None = None) -> dict[str, Any] | None:
        if quote is None:
            return None
        return app.fx.quote_view(quote, source_minor)

    @api.get("/health")
    def health() -> dict[str, Any]:
        return app.health()

    @api.get("/")
    def index() -> dict[str, Any]:
        return {
            "name": "Project Agora",
            "version": "0.1.0",
            "environment": app.config.environment,
            "note": "Synthetic proof of concept. Not a bank, not central bank money, no real funds.",
            "docs": "/docs",
            "dashboard": "/dashboard",
            "explorer": "/explorer",
            "platform": "/platform",
        }

    @api.get("/actors/me")
    def me(actor: Annotated[Actor, Depends(current_actor)]) -> dict[str, Any]:
        return actor.model_dump(mode="json")

    @api.get("/registry/participants")
    def participants(actor: Annotated[Actor, Depends(current_actor)]) -> list[dict[str, Any]]:
        return [p.model_dump(mode="json") for p in app.store.list_participants()]

    @api.get("/registry/legal-issuers")
    def legal_issuers(actor: Annotated[Actor, Depends(current_actor)]) -> list[dict[str, Any]]:
        return [i.model_dump(mode="json") for i in app.store.list_legal_issuers()]

    @api.get("/registry/accounts")
    def accounts(
        actor: Annotated[Actor, Depends(current_actor)],
        participant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        records = app.store.list_accounts(participant_id)
        visible: list[dict[str, Any]] = []
        for account in records:
            issuer = app.store.get_legal_issuer(account.legal_issuer_id)
            allowed = (
                actor.participant_id == account.participant_id
                or (issuer and actor.participant_id == issuer.booking_centre_id)
                or any(role in actor.roles for role in ("audit.read", "reconciliation.run"))
            )
            if not allowed:
                continue
            row = account.model_dump(mode="json")
            row["token_available_balance_minor"] = app.tokens.available_balance(account.account_id)
            row["token_locked_balance_minor"] = app.tokens.locked_balance(account.account_id)
            row["bank_deposit_liability_minor"] = app.ledger.deposit_balance(account.account_id)
            visible.append(row)
        return visible

    @api.post("/deposits/issue")
    def issue_deposit(
        body: DepositRequest,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        issuer = app.store.get_legal_issuer(body.issuer_id)
        if not issuer:
            raise NotFoundError(f"unknown legal issuer: {body.issuer_id}")
        amount_minor = Money.parse(body.amount, issuer.currency).minor
        if actor.participant_id != issuer.booking_centre_id:
            raise PermissionDenied("deposit API requires an actor from the issuing booking centre")
        return app.deposits.issue(
            actor_id=actor.id,
            issuer_id=body.issuer_id,
            account_id=body.account_id,
            amount_minor=amount_minor,
            reference=body.reference,
            idempotency_key=idempotency_key,
        )

    @api.post("/deposits/redeem")
    def redeem_deposit(
        body: DepositRequest,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        issuer = app.store.get_legal_issuer(body.issuer_id)
        if not issuer:
            raise NotFoundError(f"unknown legal issuer: {body.issuer_id}")
        amount_minor = Money.parse(body.amount, issuer.currency).minor
        if actor.participant_id != issuer.booking_centre_id:
            raise PermissionDenied("deposit API requires an actor from the issuing booking centre")
        return app.deposits.redeem(
            actor_id=actor.id,
            issuer_id=body.issuer_id,
            account_id=body.account_id,
            amount_minor=amount_minor,
            reference=body.reference,
            idempotency_key=idempotency_key,
        )

    @api.post("/deposits/finalize")
    def finalize_deposit(
        body: DepositFinalizeRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        return app.deposits.finalize(
            transaction_id=body.transaction_id, issuer_id=body.issuer_id, actor_id=actor.id
        )

    @api.post("/payments")
    def submit_payment(
        instruction: PaymentInstruction,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        result = app.payments.submit(instruction, actor.id, idempotency_key=idempotency_key)
        return _payment_result_view(result)

    def _payment_result_view(result) -> dict[str, Any]:
        return {
            "payment": result.payment.model_dump(mode="json"),
            "quote": _quote_view(result.quote, result.payment.source_amount_minor),
            "replayed": result.replayed,
        }

    @api.get("/payments")
    def list_payments(
        actor: Annotated[Actor, Depends(current_actor)],
        state: str | None = None,
    ) -> list[dict[str, Any]]:
        payments = app.store.list_payments()
        result: list[dict[str, Any]] = []
        for payment in payments:
            if not _can_view_payment(actor, payment):
                continue
            if state and payment.state.value != state:
                continue
            result.append(
                {
                    **payment.model_dump(mode="json"),
                    "quote": _quote_view(
                        app.payments.get_quote_for_payment(payment), payment.source_amount_minor
                    ),
                }
            )
        return result

    @api.get("/payments/by-transaction/{transaction_id}")
    def payment_by_transaction(
        transaction_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        payment = app.store.get_payment_by_transaction_id(transaction_id)
        if not payment:
            raise NotFoundError(f"unknown transaction: {transaction_id}")
        if not _can_view_payment(actor, payment):
            raise PermissionDenied("actor is not entitled to view this payment")
        return payment.model_dump(mode="json")

    @api.get("/payments/{payment_id}")
    def get_payment(
        payment_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        payment = _visible_payment(payment_id, actor)
        return {
            **payment.model_dump(mode="json"),
            "quote": _quote_view(app.payments.get_quote_for_payment(payment), payment.source_amount_minor),
        }

    @api.get("/payments/{payment_id}/events")
    def payment_events(
        payment_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        payment = _visible_payment(payment_id, actor)
        return app.store.payment_events(payment.id)

    @api.get("/payments/{payment_id}/confirmations")
    def payment_confirmations(
        payment_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        payment = _visible_payment(payment_id, actor)
        return [c.model_dump(mode="json") for c in app.store.get_confirmations(payment.transaction_id)]

    @api.get("/payments/{payment_id}/evidence")
    def payment_evidence(
        payment_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        payment = _visible_payment(payment_id, actor)
        return [e.model_dump(mode="json") for e in app.evidence.list_for_transaction(payment.transaction_id)]

    @api.post("/payments/{payment_id}/quotes/{quote_id}/accept")
    def accept_quote(
        payment_id: str,
        quote_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        _visible_payment(payment_id, actor)
        result = app.payments.accept_quote(payment_id, quote_id, actor.id, idempotency_key=idempotency_key)
        return _payment_result_view(result)

    @api.post("/payments/{payment_id}/finalize")
    def finalize_payment(
        payment_id: str,
        body: FinalizeRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _visible_payment(payment_id, actor)
        result = app.payments.finalize_payment(payment_id, body.issuer_id, actor.id)
        return _payment_result_view(result)

    @api.post("/fx/quotes")
    def create_quote(
        body: QuoteRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        quote = app.fx.request_quote(
            base_currency=body.base_currency,
            quote_currency=body.quote_currency,
            corporate_id=body.corporate_id,
            requested_by=actor.id,
            transaction_id=body.transaction_id,
            ttl_seconds=body.ttl_seconds,
        )
        return app.fx.quote_view(quote)

    @api.get("/fx/quotes/{quote_id}")
    def get_quote(
        quote_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        quote = app.store.get_quote(quote_id)
        if not quote:
            raise NotFoundError(f"unknown FX quote: {quote_id}")
        return app.fx.quote_view(quote)

    @api.post("/reconciliation/runs")
    def run_reconciliation(
        body: ReconciliationRunRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        if body.scope != "FULL":
            raise AgoraError("only FULL reconciliation runs are supported by this endpoint")
        return app.reconciliation.run_full(actor.id)

    @api.get("/reconciliation/runs")
    def list_reconciliation_runs(
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        app.auth.require(actor, "reconciliation.run")
        return app.reconciliation.list_runs()

    @api.get("/reconciliation/runs/{run_id}")
    def get_reconciliation_run(
        run_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        app.auth.require(actor, "reconciliation.run")
        return app.reconciliation.get_run(run_id)

    @api.get("/oracle/rates")
    def oracle_rates(actor: Annotated[Actor, Depends(current_actor)]) -> list[dict[str, Any]]:
        return [o.model_dump(mode="json") for o in app.oracle.dataset("fx_reference")]

    @api.get("/oracle/market-data")
    def oracle_market_data(actor: Annotated[Actor, Depends(current_actor)]) -> list[dict[str, Any]]:
        return [o.model_dump(mode="json") for o in app.oracle.dataset("market_data")]

    @api.get("/oracle/public-key")
    def oracle_public_key(actor: Annotated[Actor, Depends(current_actor)]) -> dict[str, Any]:
        return {"algorithm": "ed25519", "public_key_hex": app.oracle.public_key_hex}

    @api.post("/evidence/verify")
    def evidence_verify(
        body: EvidenceVerifyRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        return app.evidence.verify(body.uid)

    @api.post("/evidence/revoke")
    def evidence_revoke(
        body: EvidenceRevokeRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        app.evidence.revoke(body.uid, actor.id)
        return {"uid": body.uid, "revoked": True}

    @api.get("/evidence/{uid}")
    def evidence_get(
        uid: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        return app.evidence.verify(uid)

    def _require_fund_access(actor: Actor) -> None:
        if not any(role in actor.roles for role in ("fund.subscribe", "fund.manage", "fund.nav")) and not any(
            role in actor.roles for role in ("audit.read", "reconciliation.run")
        ):
            raise PermissionDenied("actor lacks fund access permission")

    @api.get("/funds")
    def list_funds(actor: Annotated[Actor, Depends(current_actor)]) -> list[dict[str, Any]]:
        _require_fund_access(actor)
        fund = app.config.fund_model()
        return [{**fund.model_dump(mode="json"), "nav": app.fund.nav(fund.id)}]

    @api.get("/funds/{fund_id}/nav")
    def fund_nav(
        fund_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_fund_access(actor)
        return app.fund.nav(fund_id)

    @api.get("/funds/positions")
    def fund_positions(
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        _require_fund_access(actor)
        participant = actor.participant_id
        if any(role in actor.roles for role in ("audit.read", "reconciliation.run", "fund.manage")):
            return app.fund.positions(None)
        return app.fund.positions(participant)

    @api.get("/funds/{fund_id}/events")
    def fund_events(
        fund_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        _require_fund_access(actor)
        app.fund.nav(fund_id)
        return app.fund.events(fund_id)

    @api.post("/funds/{fund_id}/subscriptions")
    def fund_subscribe(
        fund_id: str,
        body: FundSubscribeRequest,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        issuer_currency = app.config.fund.currency
        amount_minor = Money.parse(body.amount, issuer_currency).minor
        return app.fund.subscribe(
            actor_id=actor.id,
            fund_id=fund_id,
            cash_account_id=body.cash_account_id,
            amount_minor=amount_minor,
            idempotency_key=idempotency_key,
        )

    @api.post("/funds/{fund_id}/redemptions")
    def fund_redeem(
        fund_id: str,
        body: FundRedeemRequest,
        actor: Annotated[Actor, Depends(current_actor)],
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        return app.fund.redeem(
            actor_id=actor.id,
            fund_id=fund_id,
            cash_account_id=body.cash_account_id,
            units=body.units,
            idempotency_key=idempotency_key,
        )

    @api.get("/funds/reconciliation/units")
    def fund_unit_reconciliation(
        actor: Annotated[Actor, Depends(current_actor)],
        fund_id: str | None = None,
    ) -> dict[str, Any]:
        _require_fund_access(actor)
        return app.fund.unit_reconciliation(fund_id or app.config.fund.id)

    def _require_treasury_read(actor: Actor, participant_id: str) -> None:
        if actor.participant_id != participant_id and not any(
            role in actor.roles for role in ("audit.read", "reconciliation.run")
        ):
            raise PermissionDenied("actor is not entitled to this participant's treasury data")

    @api.get("/treasury/{participant_id}/snapshot")
    def treasury_snapshot(
        participant_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_treasury_read(actor, participant_id)
        return app.treasury.snapshot(participant_id)

    @api.get("/treasury/{participant_id}/forecasts")
    def treasury_forecasts(
        participant_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        _require_treasury_read(actor, participant_id)
        return app.treasury.list_forecasts(participant_id)

    @api.post("/treasury/{participant_id}/forecasts")
    def treasury_add_forecast(
        participant_id: str,
        body: TreasuryForecastRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        amount_minor = Money.parse(body.amount, body.currency).minor
        return app.treasury.add_forecast(
            actor_id=actor.id,
            participant_id=participant_id,
            direction=body.direction,
            currency=body.currency,
            amount_minor=amount_minor,
            due_date=body.due_date,
            description=body.description,
        )

    @api.post("/treasury/{participant_id}/forecasts/{forecast_id}/close")
    def treasury_close_forecast(
        participant_id: str,
        forecast_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        return app.treasury.close_forecast(
            actor_id=actor.id, participant_id=participant_id, forecast_id=forecast_id
        )

    @api.post("/treasury/{participant_id}/policies")
    def treasury_set_policy(
        participant_id: str,
        body: TreasuryPolicyRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        return app.treasury.set_policy(
            actor_id=actor.id,
            participant_id=participant_id,
            currency=body.currency,
            min_reserve_minor=body.min_reserve_minor,
            max_fund_investment_minor=body.max_fund_investment_minor,
            fund_redemption_days=body.fund_redemption_days,
        )

    @api.get("/treasury/{participant_id}/policies")
    def treasury_get_policy(
        participant_id: str,
        currency: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_treasury_read(actor, participant_id)
        return app.treasury.get_policy(participant_id, currency)

    def _require_iso_access(actor: Actor) -> None:
        allowed = any(role in actor.roles for role in ("audit.read", "reconciliation.run")) or any(
            role.startswith("issuance.execute:") or role.startswith("finality.finalize:")
            for role in actor.roles
        )
        if not allowed:
            raise PermissionDenied("actor lacks ISO 20022 gateway read permission")

    @api.post("/iso20022/messages")
    def ingest_iso_message(
        body: ISOMessageRequest,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_iso_access(actor)
        assert app.iso is not None
        result = app.iso.ingest(
            body.xml,
            direction=body.direction,
            expected_type=body.expected_type,
        )
        return result.as_dict()

    @api.get("/iso20022/messages")
    def list_iso_messages(
        actor: Annotated[Actor, Depends(current_actor)],
        transaction_id: str | None = None,
        status: str | None = None,
        msg_type: str | None = None,
        direction: str | None = None,
    ) -> list[dict[str, Any]]:
        _require_iso_access(actor)
        assert app.iso is not None
        messages = app.iso.list_messages(
            status=status,
            msg_type=msg_type,
            direction=direction,
            transaction_id=transaction_id,
        )
        return [message.as_dict() for message in messages]

    @api.get("/iso20022/messages/{record_id}")
    def get_iso_message(
        record_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_iso_access(actor)
        assert app.iso is not None
        message = app.iso.get_message(record_id)
        if message is None:
            raise NotFoundError(f"unknown ISO 20022 message: {record_id}")
        return message.as_dict()

    @api.get("/iso20022/messages/{record_id}/lifecycle")
    def get_iso_lifecycle(
        record_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_iso_access(actor)
        assert app.iso is not None
        return app.iso.get_lifecycle(record_id).as_dict()

    @api.get("/iso20022/correlations/{correlation_id}")
    def get_iso_correlation(
        correlation_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> list[dict[str, Any]]:
        _require_iso_access(actor)
        assert app.iso is not None
        return [message.as_dict() for message in app.iso.get_by_correlation_id(correlation_id)]

    def _require_explorer_access(actor: Actor) -> None:
        from agora.explorer import require_explorer_access

        require_explorer_access(actor)

    @api.get("/explorer", response_class=HTMLResponse)
    def explorer_page() -> str:
        from agora.explorer_ui import render_explorer_page

        return render_explorer_page()

    @api.get("/platform", response_class=HTMLResponse)
    def platform_page() -> str:
        from agora.platform_ui import render_platform_page

        return render_platform_page()

    @api.get("/explorer/search")
    def explorer_search(
        q: str,
        actor: Annotated[Actor, Depends(current_actor)],
        limit: int = 25,
    ) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import search

        return search(app, q, limit=limit)

    @api.get("/explorer/payments/{payment_id}")
    def explorer_payment(
        payment_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import payment_detail

        return payment_detail(app, payment_id)

    @api.get("/explorer/evidence/{uid}")
    def explorer_evidence(
        uid: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import evidence_detail

        return evidence_detail(app, uid)

    @api.get("/explorer/token-operations/{operation_id}")
    def explorer_token_operation(
        operation_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import token_operation_detail

        return token_operation_detail(app, operation_id)

    @api.get("/explorer/iso/{record_id}")
    def explorer_iso(
        record_id: str,
        actor: Annotated[Actor, Depends(current_actor)],
    ) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import iso_detail

        return iso_detail(app, record_id)

    @api.get("/platform/topology")
    def platform_topology(actor: Annotated[Actor, Depends(current_actor)]) -> dict[str, Any]:
        _require_explorer_access(actor)
        from agora.explorer import topology_snapshot

        return topology_snapshot(app)

    @api.get("/dashboard", response_class=HTMLResponse)
    def dashboard() -> str:
        from agora.dashboard import render_dashboard_shell

        return render_dashboard_shell()

    @api.get("/dashboard/data")
    def dashboard_data(actor: Annotated[Actor, Depends(current_actor)]) -> dict[str, Any]:
        if not any(role in actor.roles for role in ("audit.read", "reconciliation.run")):
            raise PermissionDenied("dashboard data requires audit or reconciliation permission")
        from agora.dashboard import dashboard_snapshot

        return dashboard_snapshot(app)

    return api


def jsonable_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for err in errors:
        item = {k: v for k, v in err.items() if k not in {"ctx", "url"}}
        if "ctx" in item:
            item["ctx"] = {k: str(v) for k, v in err["ctx"].items()}
        result.append(item)
    return result
