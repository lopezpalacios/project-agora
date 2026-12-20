"""Compliance evidence and the EAS integration boundary.

The default backend is an explicitly simulated local registry. It is intentionally
*mode=SIMULATED_LOCAL* and its UIDs are not Ethereum Attestation Service UIDs. The
production-oriented EAS backend is implemented in the Paladin/EAS Node bridge and is
selected with `EVIDENCE_BACKEND=eas`. EAS is an evidence layer only: this module never
decides bank settlement finality.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from agora.auth import AuthService
from agora.errors import EvidenceError, NotFoundError, ValidationError
from agora.ids import canonical_json, isoformat_utc, sha256_hex, utcnow
from agora.models import AttestationRecord, AttestationSchema
from agora.store import Store

COMMON_FIELDS = (
    "bytes32 transactionId,bytes32 instructionHash,string issuingEntity,string attestor,"
    "string recipient,string policyVersion,uint64 timestamp,uint64 expiry,bytes32 previousAttestation"
)


def _load_schemas() -> list[AttestationSchema]:
    path = Path(__file__).resolve().parent.parent / "schemas" / "eas_schemas.json"
    raw = json.loads(path.read_text())
    return [
        AttestationSchema.model_validate(
            {
                "name": item["name"],
                "schema_string": item["schema"],
                "description": item["description"],
                "version": item.get("version", "1.0.0"),
            }
        )
        for item in raw["schemas"]
    ]


SCHEMAS: list[AttestationSchema] = _load_schemas()

# Only these fields are allowed in on-chain evidence. No names, account numbers, IBANs,
# addresses, raw ISO 20022 XML or free-form personal data are permitted.
SAFE_FIELDS = {
    "transactionId",
    "instructionHash",
    "issuingEntity",
    "attestor",
    "recipient",
    "policyVersion",
    "timestamp",
    "expiry",
    "previousAttestation",
    "validationPolicy",
    "eligibilityPolicy",
    "compliancePolicy",
    "quoteReference",
    "settlementPolicy",
    "evidenceReference",
}


class EvidenceBackend(Protocol):
    mode: str

    def register_schema(self, schema: AttestationSchema) -> str | None: ...

    def attest(self, record: AttestationRecord, ref_uid: str) -> AttestationRecord: ...

    def verify(self, uid: str) -> dict[str, Any]: ...

    def revoke(self, uid: str) -> None: ...


_EXTRA_FIELD_BY_SCHEMA = {
    "payment_instruction_validation": "validationPolicy",
    "beneficiary_eligibility": "eligibilityPolicy",
    "originating_compliance_approval": "compliancePolicy",
    "fx_quote_acceptance": "quoteReference",
    "booking_centre_settlement_confirmation": "settlementPolicy",
    "final_payment_evidence": "evidenceReference",
}


def _schema_extra_field(schema_name: str) -> str:
    try:
        return _EXTRA_FIELD_BY_SCHEMA[schema_name]
    except KeyError as exc:  # pragma: no cover - guarded by _require_schema
        raise ValidationError(f"no extra evidence field configured for {schema_name}") from exc


def _extra_value(field: str, *, transaction_id: str, policy_version: str, previous_uid: str | None) -> str:
    if field == "quoteReference":
        return sha256_hex(transaction_id)
    if field == "evidenceReference":
        return previous_uid or "0x" + "0" * 64
    return policy_version


def _validate_evidence_data(data: dict[str, Any]) -> None:
    unknown = set(data) - SAFE_FIELDS
    if unknown:
        raise ValidationError(
            "evidence payload contains unsupported fields", details={"fields": sorted(unknown)}
        )
    for key, value in data.items():
        if isinstance(value, str):
            if len(value) > 256:
                raise ValidationError(f"evidence field too long: {key}")
            if "<" in value or ">" in value:
                raise ValidationError(f"raw markup is forbidden in evidence field: {key}")
        elif not isinstance(value, (int, bool)):
            raise ValidationError(f"unsupported evidence field type: {key}")


class LocalSimulatedEvidenceBackend:
    mode = "SIMULATED_LOCAL"

    def __init__(self, store: Store):
        self.store = store
        for schema in SCHEMAS:
            self.register_schema(schema)

    def register_schema(self, schema: AttestationSchema) -> str | None:
        uid = "sim-schema-" + sha256_hex(canonical_json(schema.model_dump()))[2:34]
        self.store.execute(
            "INSERT INTO schemas(name,uid,payload_json) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET "
            "uid=excluded.uid,payload_json=excluded.payload_json",
            (schema.name, uid, schema.model_dump_json()),
        )
        return uid

    def attest(self, record: AttestationRecord, ref_uid: str) -> AttestationRecord:
        uid = (
            "sim-uid-"
            + sha256_hex(
                canonical_json(
                    {
                        "schema": record.schema_name,
                        "data": record.data,
                        "attestor": record.attestor,
                        "recipient": record.recipient,
                        "ref_uid": ref_uid,
                        "issued_at": isoformat_utc(record.issued_at),
                    }
                )
            )[2:50]
        )
        self.store.execute(
            "INSERT INTO attestations(uid,schema_name,transaction_id,revoked_at,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                uid,
                record.schema_name,
                record.transaction_id,
                isoformat_utc(record.revoked_at) if record.revoked_at else None,
                record.model_copy(update={"uid": uid}).model_dump_json(),
                isoformat_utc(utcnow()),
            ),
        )
        record = record.model_copy(update={"uid": uid, "mode": self.mode})
        # Store the final mode-aware record as well.
        self.store.execute(
            "UPDATE attestations SET payload_json=? WHERE uid=?",
            (record.model_dump_json(), uid),
        )
        return record

    def _row(self, uid: str):
        row = self.store.query_one("SELECT payload_json,revoked_at FROM attestations WHERE uid=?", (uid,))
        if not row:
            raise NotFoundError(f"unknown attestation: {uid}")
        return row

    def verify(self, uid: str) -> dict[str, Any]:
        row = self._row(uid)
        record = AttestationRecord.model_validate_json(row["payload_json"])
        reasons: list[str] = []
        if row["revoked_at"] or record.revoked_at:
            reasons.append("revoked")
        if record.expires_at and record.expires_at <= utcnow():
            reasons.append("expired")
        schema = self.store.query_one("SELECT uid FROM schemas WHERE name=?", (record.schema_name,))
        if not schema:
            reasons.append("unknown_schema")
        if record.previous_uid:
            prev = self.store.query_one(
                "SELECT revoked_at,payload_json FROM attestations WHERE uid=?", (record.previous_uid,)
            )
            if not prev:
                reasons.append("previous_attestation_missing")
            elif prev["revoked_at"]:
                reasons.append("previous_attestation_revoked")
        return {
            "valid": not reasons,
            "reasons": reasons,
            "attestation": record.model_dump(mode="json"),
            "backend": self.mode,
        }

    def revoke(self, uid: str) -> None:
        record = self.get(uid)
        now = utcnow()
        record.revoked_at = now
        self.store.execute(
            "UPDATE attestations SET revoked_at=?,payload_json=? WHERE uid=?",
            (isoformat_utc(now), record.model_dump_json(), uid),
        )

    def get(self, uid: str) -> AttestationRecord:
        return AttestationRecord.model_validate_json(self._row(uid)["payload_json"])


class EvidenceService:
    """Policy-aware evidence facade used by the orchestrator."""

    def __init__(self, store: Store, auth: AuthService, backend: EvidenceBackend | None = None):
        self.store = store
        self.auth = auth
        self.backend = backend or LocalSimulatedEvidenceBackend(store)
        self.mode = self.backend.mode
        self._schemas = {s.name: s for s in SCHEMAS}

    def register_schemas(self) -> dict[str, str | None]:
        return {schema.name: self.backend.register_schema(schema) for schema in SCHEMAS}

    def schema_uid(self, schema_name: str) -> str | None:
        self._require_schema(schema_name)
        row = self.store.query_one("SELECT uid FROM schemas WHERE name=?", (schema_name,))
        return row["uid"] if row else None

    def _require_schema(self, schema_name: str) -> AttestationSchema:
        if schema_name not in self._schemas:
            raise ValidationError(f"unknown evidence schema: {schema_name}")
        return self._schemas[schema_name]

    def attest(
        self,
        *,
        schema_name: str,
        transaction_id: str,
        instruction_hash: str,
        issuing_entity: str,
        attestor: str,
        recipient: str,
        policy_version: str,
        expires_at: datetime | None = None,
        previous_uid: str | None = None,
        mode: str | None = None,
        transaction_time: datetime | None = None,
    ) -> AttestationRecord:
        from datetime import timedelta

        self._require_schema(schema_name)
        if not transaction_id or not instruction_hash:
            raise ValidationError("transaction_id and instruction_hash are required evidence fields")
        if not instruction_hash.startswith("0x") or len(instruction_hash) != 66:
            raise ValidationError("instruction_hash must be a 32-byte 0x-prefixed hex value")
        if previous_uid:
            previous = self.backend.verify(previous_uid)
            if not previous["valid"]:
                raise EvidenceError(
                    "previous attestation is not valid",
                    details={"previous_uid": previous_uid, "reasons": previous["reasons"]},
                )
        issued_at = transaction_time or utcnow()
        expiry = expires_at or (issued_at + timedelta(days=1))
        if expiry <= issued_at:
            raise ValidationError("evidence expiry must be after its timestamp")
        data = {
            # The public EAS schema carries a 32-byte digest, never the raw instruction ID.
            "transactionId": sha256_hex(transaction_id),
            "instructionHash": instruction_hash,
            "issuingEntity": issuing_entity,
            "attestor": attestor,
            "recipient": recipient,
            "policyVersion": policy_version,
            "timestamp": int(issued_at.timestamp()),
            "expiry": int(expiry.timestamp()),
            "previousAttestation": previous_uid or "0x" + "0" * 64,
        }
        extra_field = _schema_extra_field(schema_name)
        data[extra_field] = _extra_value(
            extra_field,
            transaction_id=transaction_id,
            policy_version=policy_version,
            previous_uid=previous_uid,
        )
        _validate_evidence_data(data)
        record = AttestationRecord(
            uid="",
            schema_uid=self.schema_uid(schema_name),
            schema_name=schema_name,
            transaction_id=transaction_id,
            instruction_hash=instruction_hash,
            issuing_entity=issuing_entity,
            attestor=attestor,
            recipient=recipient,
            policy_version=policy_version,
            data=data,
            issued_at=issued_at,
            expires_at=expiry,
            previous_uid=previous_uid,
            mode=mode or self.mode,
        )
        return self.backend.attest(record, previous_uid or "")

    def verify(self, uid: str) -> dict[str, Any]:
        return self.backend.verify(uid)

    def revoke(self, uid: str, actor_id: str) -> None:
        # Revocation is an explicit governance action. Local PoC roles carry evidence.revoke.
        self.auth.require(actor_id, "evidence.revoke")
        self.backend.revoke(uid)
        self.store.add_audit(actor_id, "evidence.revoke", uid, {})

    def list_for_transaction(self, transaction_id: str) -> list[AttestationRecord]:
        rows = self.store.query_all(
            "SELECT payload_json FROM attestations WHERE transaction_id=? ORDER BY created_at",
            (transaction_id,),
        )
        return [AttestationRecord.model_validate_json(r["payload_json"]) for r in rows]
