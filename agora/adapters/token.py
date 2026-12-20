"""Token adapter contract and the clearly-labelled simulated Noto adapter.

`SimulatedNotoAdapter` is not Paladin and does not claim to be. It implements the subset of
Noto behaviour the control plane relies on so the payment, finality and reconciliation logic
can be tested deterministically. The real adapter is in `agora/adapters/paladin.py` and is
verified separately against a running Paladin network.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from agora.errors import InsufficientBalance, TokenAdapterError, ValidationError
from agora.ids import isoformat_utc, new_id, utcnow
from agora.models import (
    Account,
    AccountStatus,
    LegalIssuer,
    LegalIssuerStatus,
    PvPHandle,
    TokenOperation,
    TokenReceipt,
)
from agora.store import Store


@dataclass(frozen=True)
class PvPLeg:
    issuer_id: str
    source_account_id: str
    destination_account_id: str
    amount_minor: int


class TokenNetwork(Protocol):
    name: str
    supports_atomic_pvp: bool
    network_id: str

    def mint(
        self,
        issuer_id: str,
        to_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt: ...

    def burn(
        self,
        issuer_id: str,
        from_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt: ...

    def transfer(
        self,
        issuer_id: str,
        source_account_id: str,
        destination_account_id: str,
        amount_minor: int,
        correlation_id: str,
        *,
        operation_key: str = "",
    ) -> TokenReceipt: ...

    def available_balance(self, account_id: str) -> int: ...

    def locked_balance(self, account_id: str) -> int: ...

    def supply(self, issuer_id: str) -> int: ...

    def prepare_pvp(self, transaction_id: str, legs: list[PvPLeg], correlation_id: str) -> PvPHandle: ...

    def commit_pvp(self, handle_id: str) -> TokenReceipt: ...

    def abort_pvp(self, handle_id: str) -> TokenReceipt: ...

    def health(self) -> dict[str, Any]: ...

    def describe_network(self) -> dict[str, Any]: ...


class SimulatedNotoAdapter:
    name = "simulated-noto"
    supports_atomic_pvp = True
    network_id = "simulated-single-ledger"

    def __init__(self, store: Store):
        self.store = store

    # ---- helpers ------------------------------------------------------------

    def _validate_account(self, account_id: str) -> Account:
        account = self.store.get_account(account_id)
        if not account:
            raise ValidationError(f"unknown account: {account_id}")
        if account.status is not AccountStatus.ACTIVE:
            raise ValidationError(f"account is not active: {account_id}")
        return account

    def _validate_issuer(self, issuer_id: str) -> LegalIssuer:
        issuer = self.store.get_legal_issuer(issuer_id)
        if not issuer:
            raise ValidationError(f"unknown legal issuer: {issuer_id}")
        if issuer.status is not LegalIssuerStatus.ACTIVE:
            raise ValidationError(f"legal issuer is not active: {issuer_id}")
        return issuer

    def _record_operation(
        self,
        *,
        correlation_id: str,
        issuer_id: str,
        operation: str,
        source_account_id: str | None,
        destination_account_id: str | None,
        amount_minor: int,
        status: str = "CONFIRMED",
        metadata: dict[str, Any] | None = None,
    ) -> TokenOperation:
        op = TokenOperation(
            correlation_id=correlation_id,
            legal_issuer_id=issuer_id,
            operation=operation,
            source_account_id=source_account_id,
            destination_account_id=destination_account_id,
            amount_minor=amount_minor,
            adapter=self.name,
            external_ref="SIMULATED-" + new_id("TX"),
            status=status,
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
                isoformat_utc(op.created_at),
            ),
        )
        return op

    def _credit(self, account_id: str, amount_minor: int) -> None:
        self.store.execute(
            "UPDATE token_balances SET balance_minor=balance_minor+?, updated_at=? WHERE account_id=?",
            (amount_minor, isoformat_utc(utcnow()), account_id),
        )

    def _debit(self, account_id: str, amount_minor: int) -> None:
        row = self.store.query_one(
            "SELECT balance_minor FROM token_balances WHERE account_id=?", (account_id,)
        )
        if not row or row["balance_minor"] < amount_minor:
            available = row["balance_minor"] if row else 0
            raise InsufficientBalance(
                f"insufficient simulated Noto balance for {account_id}",
                details={
                    "account_id": account_id,
                    "available_minor": available,
                    "required_minor": amount_minor,
                },
            )
        self.store.execute(
            "UPDATE token_balances SET balance_minor=balance_minor-?, updated_at=? WHERE account_id=?",
            (amount_minor, isoformat_utc(utcnow()), account_id),
        )

    def _supply(self, issuer_id: str, delta_minor: int) -> None:
        row = self.store.query_one(
            "SELECT supply_minor FROM token_supplies WHERE legal_issuer_id=?", (issuer_id,)
        )
        if not row:
            raise ValidationError(f"token supply row missing for {issuer_id}")
        new_supply = row["supply_minor"] + delta_minor
        if new_supply < 0:
            raise InsufficientBalance("token supply cannot become negative")
        self.store.execute(
            "UPDATE token_supplies SET supply_minor=?, updated_at=? WHERE legal_issuer_id=?",
            (new_supply, isoformat_utc(utcnow()), issuer_id),
        )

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
        issuer = self._validate_issuer(issuer_id)
        account = self._validate_account(to_account_id)
        if account.legal_issuer_id != issuer.id or account.currency != issuer.currency:
            raise ValidationError("mint destination is not an account of this legal issuer")
        with self.store.transaction():
            self._credit(to_account_id, amount_minor)
            self._supply(issuer_id, amount_minor)
            op = self._record_operation(
                correlation_id=correlation_id,
                issuer_id=issuer_id,
                operation="MINT",
                source_account_id=None,
                destination_account_id=to_account_id,
                amount_minor=amount_minor,
                metadata={"operation_key": operation_key},
            )
        return TokenReceipt(
            external_ref=op.external_ref or op.id, status="CONFIRMED", adapter=self.name, operations=[op]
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
        issuer = self._validate_issuer(issuer_id)
        account = self._validate_account(from_account_id)
        if account.legal_issuer_id != issuer.id or account.currency != issuer.currency:
            raise ValidationError("burn source is not an account of this legal issuer")
        with self.store.transaction():
            self._debit(from_account_id, amount_minor)
            self._supply(issuer_id, -amount_minor)
            op = self._record_operation(
                correlation_id=correlation_id,
                issuer_id=issuer_id,
                operation="BURN",
                source_account_id=from_account_id,
                destination_account_id=None,
                amount_minor=amount_minor,
                metadata={"operation_key": operation_key},
            )
        return TokenReceipt(
            external_ref=op.external_ref or op.id, status="CONFIRMED", adapter=self.name, operations=[op]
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
        if source_account_id == destination_account_id:
            raise ValidationError("source and destination accounts must differ")
        issuer = self._validate_issuer(issuer_id)
        source = self._validate_account(source_account_id)
        destination = self._validate_account(destination_account_id)
        if source.legal_issuer_id != issuer.id or source.currency != issuer.currency:
            raise ValidationError("source is not an account of this legal issuer")
        if destination.legal_issuer_id != issuer.id or destination.currency != issuer.currency:
            raise ValidationError("destination is not an account of this legal issuer")
        with self.store.transaction():
            self._debit(source_account_id, amount_minor)
            self._credit(destination_account_id, amount_minor)
            op = self._record_operation(
                correlation_id=correlation_id,
                issuer_id=issuer_id,
                operation="TRANSFER",
                source_account_id=source_account_id,
                destination_account_id=destination_account_id,
                amount_minor=amount_minor,
                metadata={"operation_key": operation_key},
            )
        return TokenReceipt(
            external_ref=op.external_ref or op.id, status="CONFIRMED", adapter=self.name, operations=[op]
        )

    def available_balance(self, account_id: str) -> int:
        row = self.store.query_one(
            "SELECT balance_minor FROM token_balances WHERE account_id=?", (account_id,)
        )
        return int(row["balance_minor"]) if row else 0

    def locked_balance(self, account_id: str) -> int:
        total = 0
        rows = self.store.query_all(
            "SELECT payload_json FROM token_locks WHERE state IN ('PREPARED','DELEGATED')"
        )
        for row in rows:
            payload = json.loads(row["payload_json"])
            for leg in payload["legs"]:
                if leg["source_account_id"] == account_id:
                    total += int(leg["amount_minor"])
        return total

    def supply(self, issuer_id: str) -> int:
        row = self.store.query_one(
            "SELECT supply_minor FROM token_supplies WHERE legal_issuer_id=?", (issuer_id,)
        )
        return int(row["supply_minor"]) if row else 0

    def prepare_pvp(self, transaction_id: str, legs: list[PvPLeg], correlation_id: str) -> PvPHandle:
        if len(legs) < 2:
            raise ValidationError("atomic PvP requires at least two legs")
        if not self.supports_atomic_pvp:
            raise TokenAdapterError("adapter does not support atomic PvP")
        required: dict[str, int] = {}
        for leg in legs:
            if leg.amount_minor <= 0:
                raise ValidationError("PvP leg amount must be positive")
            self._validate_issuer(leg.issuer_id)
            source = self._validate_account(leg.source_account_id)
            destination = self._validate_account(leg.destination_account_id)
            if source.legal_issuer_id != leg.issuer_id or destination.legal_issuer_id != leg.issuer_id:
                raise ValidationError("PvP leg is not within one legal issuer")
            required[leg.source_account_id] = required.get(leg.source_account_id, 0) + leg.amount_minor
        for account_id, amount in required.items():
            available = self.available_balance(account_id)
            if available < amount:
                raise InsufficientBalance(
                    f"insufficient available balance to lock {account_id}",
                    details={
                        "account_id": account_id,
                        "available_minor": available,
                        "required_minor": amount,
                    },
                )
        handle = PvPHandle(
            id=new_id("PVP"),
            transaction_id=transaction_id,
            adapter=self.name,
            state="PREPARED",
            metadata={
                "correlation_id": correlation_id,
                "legs": [
                    {
                        "issuer_id": leg.issuer_id,
                        "source_account_id": leg.source_account_id,
                        "destination_account_id": leg.destination_account_id,
                        "amount_minor": leg.amount_minor,
                    }
                    for leg in legs
                ],
            },
        )
        with self.store.transaction():
            for account_id, amount in required.items():
                self._debit(account_id, amount)
            now = isoformat_utc(utcnow())
            self.store.execute(
                "INSERT INTO token_locks(lock_id,transaction_id,adapter,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (handle.id, transaction_id, self.name, "PREPARED", handle.model_dump_json(), now, now),
            )
        return handle

    def _get_handle(self, handle_id: str) -> tuple[PvPHandle, str]:
        row = self.store.query_one("SELECT payload_json,state FROM token_locks WHERE lock_id=?", (handle_id,))
        if not row:
            raise ValidationError(f"unknown PvP handle: {handle_id}")
        return PvPHandle.model_validate_json(row["payload_json"]), row["state"]

    def commit_pvp(self, handle_id: str) -> TokenReceipt:
        handle, state = self._get_handle(handle_id)
        if state == "COMMITTED":
            raise TokenAdapterError("PvP handle already committed", details={"handle_id": handle_id})
        if state != "PREPARED":
            raise TokenAdapterError(
                f"PvP handle is not committable: {state}", details={"handle_id": handle_id}
            )
        operations: list[TokenOperation] = []
        with self.store.transaction():
            for leg in handle.metadata["legs"]:
                self._credit(leg["destination_account_id"], int(leg["amount_minor"]))
                operations.append(
                    self._record_operation(
                        correlation_id=handle.metadata["correlation_id"],
                        issuer_id=leg["issuer_id"],
                        operation="TRANSFER",
                        source_account_id=leg["source_account_id"],
                        destination_account_id=leg["destination_account_id"],
                        amount_minor=int(leg["amount_minor"]),
                        metadata={"pvp_handle": handle_id},
                    )
                )
            now = isoformat_utc(utcnow())
            self.store.execute(
                "UPDATE token_locks SET state='COMMITTED',updated_at=? WHERE lock_id=?",
                (now, handle_id),
            )
        return TokenReceipt(
            external_ref="SIMULATED-" + handle_id,
            status="CONFIRMED",
            adapter=self.name,
            operations=operations,
        )

    def abort_pvp(self, handle_id: str) -> TokenReceipt:
        handle, state = self._get_handle(handle_id)
        if state == "ABORTED":
            return TokenReceipt(
                external_ref="SIMULATED-" + handle_id, status="ABORTED", adapter=self.name, operations=[]
            )
        if state != "PREPARED":
            raise TokenAdapterError(f"PvP handle cannot be aborted from {state}")
        operations: list[TokenOperation] = []
        with self.store.transaction():
            for leg in handle.metadata["legs"]:
                self._credit(leg["source_account_id"], int(leg["amount_minor"]))
                operations.append(
                    self._record_operation(
                        correlation_id=handle.metadata["correlation_id"],
                        issuer_id=leg["issuer_id"],
                        operation="ABORT_PVP",
                        source_account_id=leg["source_account_id"],
                        destination_account_id=None,
                        amount_minor=int(leg["amount_minor"]),
                        status="ABORTED",
                        metadata={"pvp_handle": handle_id},
                    )
                )
            now = isoformat_utc(utcnow())
            self.store.execute(
                "UPDATE token_locks SET state='ABORTED',updated_at=? WHERE lock_id=?",
                (now, handle_id),
            )
        return TokenReceipt(
            external_ref="SIMULATED-" + handle_id, status="ABORTED", adapter=self.name, operations=operations
        )

    def health(self) -> dict[str, Any]:
        return {"adapter": self.name, "status": "ok", "note": "SIMULATED - not Paladin Noto"}

    def describe_network(self) -> dict[str, Any]:
        tokens = {}
        for issuer in self.store.list_legal_issuers():
            tokens[issuer.id] = {
                "issuer_id": issuer.id,
                "address": None,
                "name": f"Simulated {issuer.currency.value} deposit",
                "symbol": f"SIM-{issuer.currency.value}",
                "supply": self.supply(issuer.id),
                "notary_identity": issuer.notary_identity,
                "simulated": True,
            }
        return {
            "adapter": self.name,
            "mode": "simulated",
            "network_id": self.network_id,
            "atomic_pvp": self.supports_atomic_pvp,
            "status": "ok",
            "simulated": True,
            "health": self.health(),
            "tokens": tokens,
            "chain_nodes": [],
            "eas": None,
            "pente_groups": 0,
            "errors": [],
        }
