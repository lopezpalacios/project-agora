"""Cross-network messaging protocol harness.

This module models the control-plane envelope for two independent ledgers. It is a
SIMULATED protocol harness: both networks run in one process and share a trusted
transaction registry. It is not a light-client bridge, does not prove token state across
ledgers, and does not implement atomic cross-network settlement.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import BaseModel, ConfigDict

from agora.ids import canonical_json, isoformat_utc, sha256_hex, utcnow


class CrossNetworkError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class CrossNetworkEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: str
    correlation_id: str
    source_network: str
    destination_network: str
    message_type: str
    sender_identity: str
    payload: dict[str, Any]
    payload_hash: str
    source_tx_ref: str
    source_tx_hash: str
    nonce: str
    created_at: datetime
    deadline: datetime
    signature: str = ""


class DeliveryReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_id: str
    correlation_id: str
    source_network: str
    destination_network: str
    status: str
    received_at: datetime
    detail: str
    signature: str = ""


@dataclass
class _NetworkState:
    network_id: str
    private_key: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    transactions: dict[str, dict[str, Any]] = field(default_factory=dict)
    inbox: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    nonces: set[tuple[str, str]] = field(default_factory=set)
    outbox: list[dict[str, Any]] = field(default_factory=list)

    def sign(self, payload: dict[str, Any]) -> str:
        return self.private_key.sign(canonical_json(payload).encode("utf-8")).hex()

    def verify(self, payload: dict[str, Any], signature: str) -> bool:
        try:
            self.private_key.public_key().verify(
                bytes.fromhex(signature), canonical_json(payload).encode("utf-8")
            )
            return True
        except Exception:
            return False


def _signing_payload(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json", exclude={"signature"})


class CrossNetworkHarness:
    mode = "SIMULATED_CROSS_NETWORK"

    def __init__(self, network_ids: tuple[str, ...] = ("EUR-NET", "USD-NET")):
        self.networks: dict[str, _NetworkState] = {
            network_id: _NetworkState(network_id) for network_id in network_ids
        }
        self.processors: dict[str, Callable[[CrossNetworkEnvelope], dict[str, Any]]] = {}

    # ---- source side --------------------------------------------------------

    def register_processor(
        self, message_type: str, processor: Callable[[CrossNetworkEnvelope], dict[str, Any]]
    ) -> None:
        self.processors[message_type] = processor

    def record_source_transaction(
        self, network_id: str, tx_ref: str, payload: dict[str, Any], *, finalized: bool = True
    ) -> dict[str, Any]:
        network = self._network(network_id)
        record = {
            "tx_ref": tx_ref,
            "payload_hash": sha256_hex(canonical_json(payload)),
            "finalized": finalized,
            "recorded_at": isoformat_utc(utcnow()),
        }
        network.transactions[tx_ref] = record
        return record

    def create_envelope(
        self,
        *,
        source_network: str,
        destination_network: str,
        message_type: str,
        sender_identity: str,
        correlation_id: str,
        payload: dict[str, Any],
        source_tx_ref: str,
        timeout_seconds: int = 60,
    ) -> CrossNetworkEnvelope:
        source = self._network(source_network)
        self._network(destination_network)
        if timeout_seconds <= 0:
            raise CrossNetworkError("INVALID_DEADLINE", "timeout_seconds must be positive")
        tx = source.transactions.get(source_tx_ref)
        payload_hash = sha256_hex(canonical_json(payload))
        source_tx_hash = tx["payload_hash"] if tx else "0x" + "0" * 64
        now = utcnow()
        envelope = CrossNetworkEnvelope(
            message_id="XN-" + secrets.token_hex(12).upper(),
            correlation_id=correlation_id,
            source_network=source_network,
            destination_network=destination_network,
            message_type=message_type,
            sender_identity=sender_identity,
            payload=payload,
            payload_hash=payload_hash,
            source_tx_ref=source_tx_ref,
            source_tx_hash=source_tx_hash,
            nonce=secrets.token_hex(16),
            created_at=now,
            deadline=now + timedelta(seconds=timeout_seconds),
        )
        envelope.signature = source.sign(_signing_payload(envelope))
        source.outbox.append(envelope.model_dump(mode="json"))
        return envelope

    # ---- destination side ---------------------------------------------------

    def _verify_source_transaction(self, envelope: CrossNetworkEnvelope) -> None:
        source = self._network(envelope.source_network)
        tx = source.transactions.get(envelope.source_tx_ref)
        if not tx:
            raise CrossNetworkError("SOURCE_TX_UNKNOWN", "source transaction is not known")
        if not tx["finalized"]:
            raise CrossNetworkError("SOURCE_TX_NOT_FINAL", "source transaction is not final on its network")
        if tx["payload_hash"] != envelope.payload_hash or tx["payload_hash"] != envelope.source_tx_hash:
            raise CrossNetworkError(
                "SOURCE_TX_BINDING_MISMATCH", "envelope does not match the recorded source transaction"
            )

    def deliver(self, envelope: CrossNetworkEnvelope, *, now: datetime | None = None) -> DeliveryReceipt:
        destination = self._network(envelope.destination_network)
        source = self._network(envelope.source_network)
        if not source.verify(_signing_payload(envelope), envelope.signature):
            raise CrossNetworkError("BAD_SIGNATURE", "envelope signature is not valid for its source network")
        if envelope.destination_network not in self.networks:
            raise CrossNetworkError("UNKNOWN_DESTINATION", "destination network is not known")
        if envelope.destination_network != destination.network_id:
            raise CrossNetworkError("WRONG_DESTINATION", "envelope is addressed to a different network")
        check_time = now or utcnow()
        if check_time > envelope.deadline:
            raise CrossNetworkError("ENVELOPE_EXPIRED", "envelope deadline has passed")
        key = (envelope.source_network, envelope.message_id)
        existing = destination.inbox.get(key)
        if existing:
            if existing["payload_hash"] != envelope.payload_hash:
                raise CrossNetworkError("MESSAGE_ID_CONFLICT", "message id reused with different content")
            return DeliveryReceipt.model_validate({**existing["receipt"], "status": "DUPLICATE"})
        nonce_key = (envelope.source_network, envelope.nonce)
        if nonce_key in destination.nonces:
            raise CrossNetworkError("NONCE_REPLAY", "nonce was already used on this destination")
        self._verify_source_transaction(envelope)
        detail: dict[str, Any] = {"processed": False}
        try:
            processor = self.processors.get(envelope.message_type)
            if processor is not None:
                detail = processor(envelope) or {"processed": True}
        except Exception as exc:
            raise CrossNetworkError("PROCESSOR_FAILED", f"destination processing failed: {exc}") from exc
        now_utc = check_time
        receipt = DeliveryReceipt(
            message_id=envelope.message_id,
            correlation_id=envelope.correlation_id,
            source_network=envelope.source_network,
            destination_network=envelope.destination_network,
            status="DELIVERED",
            received_at=now_utc,
            detail=canonical_json(detail),
        )
        receipt.signature = destination.sign(_signing_payload(receipt))
        destination.inbox[key] = {
            "payload_hash": envelope.payload_hash,
            "receipt": receipt.model_dump(mode="json"),
            "nonce": envelope.nonce,
            "processed_at": isoformat_utc(now_utc),
        }
        destination.nonces.add(nonce_key)
        return receipt

    def verify_receipt(self, receipt: DeliveryReceipt) -> bool:
        destination = self.networks.get(receipt.destination_network)
        if not destination:
            return False
        return destination.verify(_signing_payload(receipt), receipt.signature)

    def inbox(self, network_id: str) -> list[dict[str, Any]]:
        network = self._network(network_id)
        return [
            {
                "source_network": source_network,
                "message_id": message_id,
                **value,
            }
            for (source_network, message_id), value in network.inbox.items()
        ]

    def _network(self, network_id: str) -> _NetworkState:
        network = self.networks.get(network_id)
        if not network:
            raise CrossNetworkError("UNKNOWN_NETWORK", f"unknown network: {network_id}")
        return network
