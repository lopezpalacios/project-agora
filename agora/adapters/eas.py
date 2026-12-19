"""On-chain Ethereum Attestation Service backend.

The bridge deploys EAS v1.4.0 contracts and the six Agora schemas on the local Besu
network. Only digests and policy metadata are written on-chain. EAS is an evidence layer:
the domain orchestrator, not EAS, decides settlement finality.
"""

from __future__ import annotations

from typing import Any

from agora.adapters.bridge import BridgeError, ChainBridgeClient
from agora.errors import EvidenceError, NotFoundError
from agora.evidence import SCHEMAS
from agora.ids import isoformat_utc, utcnow
from agora.models import AttestationRecord, AttestationSchema
from agora.store import Store


class EASAttestationBackend:
    mode = "EAS_ONCHAIN"

    def __init__(
        self, store: Store, bridge: ChainBridgeClient, *, admin_identity: str = "orchestrator@node4"
    ):
        self.store = store
        self.bridge = bridge
        self.admin_identity = admin_identity
        self._ensured = False

    def _ensure(self) -> dict[str, Any]:
        if not self._ensured:
            try:
                result = self.bridge.post("/eas/ensure", {"admin_identity": self.admin_identity})
            except BridgeError as exc:
                raise EvidenceError(str(exc), details=exc.details) from exc
            for name, uid in (result.get("schema_uids") or {}).items():
                definition = next((s for s in SCHEMAS if s.name == name), None)
                if definition:
                    self.store.execute(
                        "INSERT INTO schemas(name,uid,payload_json) VALUES(?,?,?) "
                        "ON CONFLICT(name) DO UPDATE SET uid=excluded.uid,payload_json=excluded.payload_json",
                        (name, uid, definition.model_dump_json()),
                    )
            self._ensured = True
            return result
        return {}

    def register_schema(self, schema: AttestationSchema) -> str | None:
        self._ensure()
        row = self.store.query_one("SELECT uid FROM schemas WHERE name=?", (schema.name,))
        if not row:
            raise EvidenceError(f"EAS schema was not registered: {schema.name}")
        return row["uid"]

    def _store_record(self, record: AttestationRecord) -> None:
        self.store.execute(
            "INSERT INTO attestations(uid,schema_name,transaction_id,revoked_at,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET revoked_at=excluded.revoked_at,"
            "payload_json=excluded.payload_json",
            (
                record.uid,
                record.schema_name,
                record.transaction_id,
                isoformat_utc(record.revoked_at) if record.revoked_at else None,
                record.model_dump_json(),
                isoformat_utc(utcnow()),
            ),
        )

    def attest(self, record: AttestationRecord, ref_uid: str) -> AttestationRecord:
        self._ensure()
        try:
            result = self.bridge.post(
                "/eas/attest",
                {
                    "schema_name": record.schema_name,
                    "fields": record.data,
                    "attester_identity": record.attestor,
                    "admin_identity": self.admin_identity,
                },
            )
        except BridgeError as exc:
            raise EvidenceError(str(exc), details=exc.details) from exc
        final = record.model_copy(
            update={
                "uid": result["uid"],
                "schema_uid": result["schema_uid"],
                "mode": self.mode,
                "tx_hash": result.get("transaction_hash"),
                "previous_uid": record.previous_uid or None,
            }
        )
        self._store_record(final)
        return final

    def verify(self, uid: str) -> dict[str, Any]:
        try:
            result = self.bridge.post("/eas/verify", {"uid": uid})
        except BridgeError as exc:
            raise EvidenceError(str(exc), details=exc.details) from exc
        result["backend"] = self.mode
        return result

    def revoke(self, uid: str) -> None:
        row = self.store.query_one("SELECT payload_json FROM attestations WHERE uid=?", (uid,))
        if not row:
            raise NotFoundError(f"EAS attestation is not mirrored locally: {uid}")
        record = AttestationRecord.model_validate_json(row["payload_json"])
        try:
            self.bridge.post(
                "/eas/revoke",
                {
                    "uid": uid,
                    "attester_identity": record.attestor,
                    "admin_identity": self.admin_identity,
                },
            )
        except BridgeError as exc:
            raise EvidenceError(str(exc), details=exc.details) from exc
        now = utcnow()
        record.revoked_at = now
        self._store_record(record)
