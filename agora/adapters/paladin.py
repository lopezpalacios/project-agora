"""Adapter for real Paladin Noto v1.0.0 tokens through the local chain bridge.

Noto has no totalSupply RPC. Supply is derived by the bridge from confirmed mint and
burn receipts, and locked positions are observed from bridge-tracked Noto locks. Those
limitations are reported to reconciliation rather than hidden.
"""

from __future__ import annotations

import json
from typing import Any

from agora.adapters.bridge import BridgeError, ChainBridgeClient
from agora.adapters.token import PvPLeg
from agora.config import AgoraConfig
from agora.errors import InsufficientBalance, TokenAdapterError, ValidationError
from agora.ids import isoformat_utc, utcnow
from agora.models import (
    AccountStatus,
    PvPHandle,
    TokenOperation,
    TokenReceipt,
)
from agora.store import Store


class PaladinNotoAdapter:
    name = "paladin-noto"
    supports_atomic_pvp = True
    network_id = "paladin-shared-besu"

    def __init__(self, store: Store, config: AgoraConfig, bridge: ChainBridgeClient):
        self.store = store
        self.config = config
        self.bridge = bridge
        self._tokens: dict[str, dict[str, Any]] = {}

    # ---- identity and provisioning helpers ---------------------------------

    def _identity_for_account(self, account_id: str) -> str:
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError(f"unknown account: {account_id}")
        identity = self.config.paladin.participant_identities.get(account.participant_id)
        if not identity:
            raise TokenAdapterError(
                f"no Paladin identity configured for account participant {account.participant_id}"
            )
        return identity

    def _issuer(self, issuer_id: str):
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            raise ValidationError(f"unknown legal issuer: {issuer_id}")
        return issuer

    def ensure_token(self, issuer_id: str) -> dict[str, Any]:
        if issuer_id in self._tokens:
            return self._tokens[issuer_id]
        issuer = self._issuer(issuer_id)
        try:
            token = self.bridge.post(
                "/tokens/ensure",
                {
                    "issuer_id": issuer.id,
                    "name": f"Agora {issuer.currency.value} deposit",
                    "symbol": f"AG-{issuer.currency.value}",
                    "notary_identity": issuer.notary_identity,
                },
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        if issuer.noto_deployment_id != token["address"]:
            self.store.save_legal_issuer(issuer.model_copy(update={"noto_deployment_id": token["address"]}))
        self._tokens[issuer_id] = token
        return token

    def ensure_all_tokens(self) -> dict[str, str]:
        return {
            issuer.id: self.ensure_token(issuer.id)["address"] for issuer in self.store.list_legal_issuers()
        }

    def _record_operation(
        self,
        *,
        correlation_id: str,
        issuer_id: str,
        operation: str,
        source_account_id: str | None,
        destination_account_id: str | None,
        amount_minor: int,
        external_ref: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> TokenOperation:
        row = self.store.query_one(
            "SELECT * FROM token_operations WHERE correlation_id=? AND legal_issuer_id=? "
            "AND operation=? AND COALESCE(source_account_id,'')=? AND "
            "COALESCE(destination_account_id,'')=? AND amount_minor=? AND status='CONFIRMED'",
            (
                correlation_id,
                issuer_id,
                operation,
                source_account_id or "",
                destination_account_id or "",
                amount_minor,
            ),
        )
        if row:
            return TokenOperation(
                id=row["id"],
                correlation_id=row["correlation_id"],
                legal_issuer_id=row["legal_issuer_id"],
                operation=row["operation"],
                source_account_id=row["source_account_id"],
                destination_account_id=row["destination_account_id"],
                amount_minor=row["amount_minor"],
                adapter=row["adapter"],
                external_ref=row["external_ref"],
                status=row["status"],
                metadata=json.loads(row["metadata_json"]),
                created_at=row["created_at"],
            )
        op = TokenOperation(
            correlation_id=correlation_id,
            legal_issuer_id=issuer_id,
            operation=operation,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount_minor=amount_minor,
            adapter=self.name,
            external_ref=external_ref,
            status="CONFIRMED",
            metadata=metadata or {},
        )
        self.store.execute(
            "INSERT INTO token_operations(id,correlation_id,legal_issuer_id,operation,source_account_id,"
            "destination_account_id,amount_minor,adapter,external_ref,status,metadata_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                op.id,
                op.correlation_id,
                op.legal_issuer_id,
                op.operation,
                op.source_account_id,
                op.destination_account_id,
                op.amount_minor,
                op.adapter,
                op.external_ref,
                op.status,
                json.dumps(op.metadata, sort_keys=True, default=str),
                isoformat_utc(utcnow()),
            ),
        )
        return op

    # ---- TokenNetwork -------------------------------------------------------

    def mint(
        self,
        issuer_id: str,
        to_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt:
        if amount_minor <= 0:
            raise ValidationError("mint amount must be positive")
        self.ensure_token(issuer_id)
        identity = self._identity_for_account(to_account_id)
        try:
            result = self.bridge.post(
                "/tokens/mint",
                {
                    "issuer_id": issuer_id,
                    "holder_identity": identity,
                    "amount": str(amount_minor),
                    "idempotency_key": operation_key or correlation_id,
                },
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        return self._operation_from_result(
            result,
            correlation_id=correlation_id,
            issuer_id=issuer_id,
            operation="MINT",
            source_account_id=None,
            destination_account_id=to_account_id,
            amount_minor=amount_minor,
        )

    def burn(
        self,
        issuer_id: str,
        from_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt:
        if amount_minor <= 0:
            raise ValidationError("burn amount must be positive")
        self.ensure_token(issuer_id)
        identity = self._identity_for_account(from_account_id)
        try:
            result = self.bridge.post(
                "/tokens/burn",
                {
                    "issuer_id": issuer_id,
                    "holder_identity": identity,
                    "amount": str(amount_minor),
                    "idempotency_key": operation_key or correlation_id,
                },
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        return self._operation_from_result(
            result,
            correlation_id=correlation_id,
            issuer_id=issuer_id,
            operation="BURN",
            source_account_id=from_account_id,
            destination_account_id=None,
            amount_minor=amount_minor,
        )

    def transfer(
        self,
        issuer_id: str,
        source_account_id: str,
        destination_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt:
        if amount_minor <= 0:
            raise ValidationError("transfer amount must be positive")
        self.ensure_token(issuer_id)
        if self.available_balance(source_account_id) < amount_minor:
            raise InsufficientBalance(f"insufficient available Noto balance for {source_account_id}")
        try:
            result = self.bridge.post(
                "/tokens/transfer",
                {
                    "issuer_id": issuer_id,
                    "from_identity": self._identity_for_account(source_account_id),
                    "to_identity": self._identity_for_account(destination_account_id),
                    "amount": str(amount_minor),
                    "idempotency_key": operation_key or correlation_id,
                },
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        return self._operation_from_result(
            result,
            correlation_id=correlation_id,
            issuer_id=issuer_id,
            operation="TRANSFER",
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount_minor=amount_minor,
        )

    def _operation_from_result(
        self,
        result: dict[str, Any],
        *,
        correlation_id: str,
        issuer_id: str,
        operation: str,
        source_account_id: str | None,
        destination_account_id: str | None,
        amount_minor: int,
    ) -> TokenReceipt:
        if not result.get("success", False) and not result.get("idempotent_replay", False):
            raise TokenAdapterError(
                f"Paladin Noto {operation.lower()} did not confirm", details={"result": result}
            )
        op = self._record_operation(
            correlation_id=correlation_id,
            issuer_id=issuer_id,
            operation=operation,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount_minor=amount_minor,
            external_ref=result.get("transaction_hash"),
            metadata={"bridge_transaction_id": result.get("transaction_id")},
        )
        return TokenReceipt(
            external_ref=result.get("transaction_hash") or op.external_ref or "",
            status="CONFIRMED",
            adapter=self.name,
            operations=[op],
        )

    def _balance_view(self, account_id: str) -> dict[str, Any]:
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError(f"unknown account: {account_id}")
        self.ensure_token(account.legal_issuer_id)
        if account.status is not AccountStatus.ACTIVE:
            # Still allow balance inspection for reconciliation, but no new operations.
            pass
        identity = self._identity_for_account(account_id)
        try:
            return self.bridge.post(
                "/tokens/balance",
                {"issuer_id": account.legal_issuer_id, "identity": identity},
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc

    def available_balance(self, account_id: str) -> int:
        return int(self._balance_view(account_id)["available"])

    def locked_balance(self, account_id: str) -> int:
        return int(self._balance_view(account_id)["locked"])

    def supply(self, issuer_id: str) -> int:
        self.ensure_token(issuer_id)
        try:
            return int(self.bridge.post("/tokens/supply", {"issuer_id": issuer_id})["supply"])
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc

    # ---- atomic PvP ---------------------------------------------------------

    def prepare_pvp(self, transaction_id: str, legs: list[PvPLeg], correlation_id: str) -> PvPHandle:
        payload_legs = []
        bridge_legs = []
        for leg in legs:
            token = self.ensure_token(leg.issuer_id)
            payload_legs.append(
                {
                    "issuer_id": leg.issuer_id,
                    "source_account_id": leg.source_account_id,
                    "destination_account_id": leg.destination_account_id,
                    "amount_minor": leg.amount_minor,
                    "token_address": token["address"],
                }
            )
            bridge_legs.append(
                {
                    "token_address": token["address"],
                    "issuer_id": leg.issuer_id,
                    "from_identity": self._identity_for_account(leg.source_account_id),
                    "to_identity": self._identity_for_account(leg.destination_account_id),
                    "amount": str(leg.amount_minor),
                }
            )
        try:
            result = self.bridge.post(
                "/pvp/prepare",
                {
                    "transaction_id": transaction_id,
                    "legs": bridge_legs,
                    "admin_identity": self.config.evidence.orchestrator_identity,
                },
            )
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        handle_id = result["handle_id"]
        now = isoformat_utc(utcnow())
        payload = {
            "correlation_id": correlation_id,
            "transaction_id": transaction_id,
            "legs": payload_legs,
            "bridge": result,
        }
        with self.store.transaction() as db:
            db.execute(
                "INSERT INTO token_locks(lock_id,transaction_id,adapter,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(lock_id) DO UPDATE SET state=excluded.state,"
                "payload_json=excluded.payload_json,updated_at=excluded.updated_at",
                (handle_id, transaction_id, self.name, "PREPARED", json.dumps(payload), now, now),
            )
        return PvPHandle(
            id=handle_id,
            transaction_id=transaction_id,
            adapter=self.name,
            state="RESERVED",
            metadata={"correlation_id": correlation_id, "legs": payload_legs, "bridge": result},
        )

    def _handle_row(self, handle_id: str):
        row = self.store.query_one(
            "SELECT payload_json,state FROM token_locks WHERE lock_id=? AND adapter=?",
            (handle_id, self.name),
        )
        if not row:
            raise TokenAdapterError(f"unknown bridge PvP handle: {handle_id}")
        return json.loads(row["payload_json"]), row["state"]

    def commit_pvp(self, handle_id: str) -> TokenReceipt:
        payload, state = self._handle_row(handle_id)
        if state == "COMMITTED":
            raise TokenAdapterError("PvP handle is already committed")
        if state not in {"PREPARED", "DELEGATED"}:
            raise TokenAdapterError(f"PvP handle is not committable: {state}")
        try:
            result = self.bridge.post("/pvp/commit", {"handle_id": handle_id})
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        operations: list[TokenOperation] = []
        for leg in payload["legs"]:
            operations.append(
                self._record_operation(
                    correlation_id=payload["correlation_id"],
                    issuer_id=leg["issuer_id"],
                    operation="TRANSFER",
                    source_account_id=leg["source_account_id"],
                    destination_account_id=leg["destination_account_id"],
                    amount_minor=int(leg["amount_minor"]),
                    external_ref=result.get("commit_tx"),
                    metadata={"pvp_handle": handle_id, "bridge_tx": result.get("commit_tx")},
                )
            )
        now = isoformat_utc(utcnow())
        self.store.execute(
            "UPDATE token_locks SET state='COMMITTED',payload_json=?,updated_at=? WHERE lock_id=?",
            (
                json.dumps({**payload, "commit": result}),
                now,
                handle_id,
            ),
        )
        return TokenReceipt(
            external_ref=result.get("commit_tx") or handle_id,
            status="CONFIRMED",
            adapter=self.name,
            operations=operations,
        )

    def abort_pvp(self, handle_id: str) -> TokenReceipt:
        payload, state = self._handle_row(handle_id)
        if state == "ABORTED":
            return TokenReceipt(external_ref=handle_id, status="ABORTED", adapter=self.name, operations=[])
        try:
            result = self.bridge.post("/pvp/abort", {"handle_id": handle_id})
        except BridgeError as exc:
            raise TokenAdapterError(str(exc), details=exc.details) from exc
        self.store.execute(
            "UPDATE token_locks SET state='ABORTED',payload_json=?,updated_at=? WHERE lock_id=?",
            (json.dumps({**payload, "abort": result}), isoformat_utc(utcnow()), handle_id),
        )
        return TokenReceipt(external_ref=handle_id, status="ABORTED", adapter=self.name, operations=[])

    def health(self) -> dict[str, Any]:
        try:
            bridge = self.bridge.get("/health")
        except BridgeError as exc:
            return {"adapter": self.name, "status": "unavailable", "error": str(exc)}
        return {
            "adapter": self.name,
            "status": bridge.get("status"),
            "network": self.network_id,
            "atomic_pvp": self.supports_atomic_pvp,
            "bridge": bridge,
        }

    def describe_network(self) -> dict[str, Any]:
        """Read-only network snapshot for the platform visualization.

        Uses a short-lived bridge client so an unavailable chain cannot stall a
        dashboard render for the bridge's full transaction timeout.
        """
        quick = ChainBridgeClient(base_url=self.bridge.base_url, token=self.bridge.token, timeout=5.0)
        errors: list[str] = []
        health: dict[str, Any] | None = None
        chain_nodes: list[dict[str, Any]] = []
        eas_status: dict[str, Any] | None = None
        pente_groups = 0
        try:
            health = quick.get("/health")
        except BridgeError as exc:
            errors.append(f"health: {exc}")
        if health is None:
            return {
                "adapter": self.name,
                "mode": "paladin",
                "network_id": self.network_id,
                "atomic_pvp": self.supports_atomic_pvp,
                "status": "unavailable",
                "simulated": False,
                "health": None,
                "bridge": None,
                "tokens": {},
                "chain_nodes": [],
                "eas": None,
                "pente_groups": 0,
                "errors": errors,
            }
        for label, request in (
            ("network", lambda: quick.get("/network/status")),
            ("eas", lambda: quick.get("/eas/status")),
        ):
            try:
                result = request()
                if label == "network":
                    chain_nodes = list(result.get("nodes", []))
                else:
                    eas_status = result
            except BridgeError as exc:
                errors.append(f"{label}: {exc}")
        try:
            pente = quick.get("/pente/groups")
            pente_groups = len(pente.get("groups", []))
        except BridgeError as exc:
            errors.append(f"pente: {exc}")

        tokens: dict[str, Any] = {}
        for issuer in self.store.list_legal_issuers():
            try:
                meta = quick.post("/tokens/metadata", {"issuer_id": issuer.id})
                tokens[issuer.id] = {
                    "issuer_id": issuer.id,
                    "address": meta.get("address"),
                    "name": meta.get("name"),
                    "symbol": meta.get("symbol"),
                    "supply": int(meta.get("supply", "0")),
                    "notary_identity": meta.get("notary_identity"),
                    "deployed_tx": meta.get("deployed_tx"),
                    "deployed_at": meta.get("deployed_at"),
                    "simulated": False,
                }
            except (BridgeError, ValueError) as exc:
                tokens[issuer.id] = {
                    "issuer_id": issuer.id,
                    "address": issuer.noto_deployment_id,
                    "name": None,
                    "symbol": None,
                    "supply": None,
                    "notary_identity": issuer.notary_identity,
                    "simulated": False,
                    "error": str(exc),
                }
                errors.append(f"token {issuer.id}: {exc}")
        nodes_ok = bool(chain_nodes) and all(node.get("status") == "ok" for node in chain_nodes)
        status = "ok" if health and health.get("status") == "ok" and not errors and nodes_ok else "degraded"
        return {
            "adapter": self.name,
            "mode": "paladin",
            "network_id": self.network_id,
            "atomic_pvp": self.supports_atomic_pvp,
            "status": status,
            "simulated": False,
            "health": health,
            "bridge": health,
            "tokens": tokens,
            "chain_nodes": chain_nodes,
            "eas": eas_status,
            "pente_groups": pente_groups,
            "errors": errors,
        }
