#!/usr/bin/env python3
"""Real Pente privacy-group and EAS lifecycle smoke test through the chain bridge."""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from agora.adapters.bridge import BridgeError, ChainBridgeClient
    from agora.config import load_config
    from agora.ids import sha256_hex

    bridge = ChainBridgeClient()
    config = load_config()
    report: dict = {"checked_at": datetime.now(UTC).isoformat(), "note": "Synthetic local PoC verification."}

    # EAS lifecycle against the already deployed EAS v1.4.0 contracts and schemas.
    schema_name = "payment_instruction_validation"
    now = int(time.time())
    zero = "0x" + "0" * 64
    uid_tag = sha256_hex(f"AGORA-EAS-SMOKE-{now}")
    fields = {
        "transactionId": uid_tag,
        "instructionHash": sha256_hex("AGORA-EAS-SMOKE-INFO"),
        "issuingEntity": "LE-EUR-BC",
        "attestor": config.evidence.orchestrator_identity,
        "recipient": "LE-CORP-A",
        "policyVersion": config.policy_version,
        "timestamp": now,
        "expiry": now + 3600,
        "previousAttestation": zero,
        "validationPolicy": config.policy_version,
    }
    attestation = bridge.post(
        "/eas/attest",
        {
            "schema_name": schema_name,
            "fields": fields,
            "attester_identity": config.evidence.orchestrator_identity,
            "admin_identity": config.evidence.orchestrator_identity,
        },
    )
    valid = bridge.post("/eas/verify", {"uid": attestation["uid"]})
    revoked = bridge.post(
        "/eas/revoke",
        {
            "uid": attestation["uid"],
            "attester_identity": config.evidence.orchestrator_identity,
            "admin_identity": config.evidence.orchestrator_identity,
        },
    )
    after_revoke = bridge.post("/eas/verify", {"uid": attestation["uid"]})

    # A short-lived attestation exercised through real time to test EAS expiry.
    expiring_fields = {
        **fields,
        "transactionId": sha256_hex(f"AGORA-EAS-EXPIRY-{now}"),
        "timestamp": now,
        "expiry": int(time.time()) + 2,
    }
    expiring = bridge.post(
        "/eas/attest",
        {
            "schema_name": schema_name,
            "fields": expiring_fields,
            "attester_identity": config.evidence.orchestrator_identity,
        },
    )
    before_expiry = bridge.post("/eas/verify", {"uid": expiring["uid"]})
    time.sleep(3)
    after_expiry = bridge.post("/eas/verify", {"uid": expiring["uid"]})

    report["eas"] = {
        "schema": schema_name,
        "attestation_uid": attestation["uid"],
        "attestation_tx": attestation.get("transaction_hash"),
        "verify_before_revoke": valid,
        "revoke": revoked,
        "verify_after_revoke": after_revoke,
        "expiring_uid": expiring["uid"],
        "verify_before_expiry": before_expiry,
        "verify_after_expiry": after_expiry,
    }

    # Pente privacy group with a private approval registry. Node3 is an outsider.
    group = bridge.post(
        "/pente/approval-groups",
        {
            "name": "agora-real-fx-approval",
            "members": ["eurCompliance@node1", "usdCompliance@node2"],
        },
    )
    payment_id = "0x" + "ab" * 32
    policy_hash = "0x" + "cd" * 32
    approve = bridge.post(
        "/pente/approve",
        {
            "group_id": group["id"],
            "payment_id": payment_id,
            "policy_hash": policy_hash,
            "approver_identity": "eurCompliance@node1",
        },
    )
    member_read = bridge.post(
        "/pente/read",
        {
            "group_id": group["id"],
            "payment_id": payment_id,
            "approver_identity": "eurCompliance@node1",
            "reader_identity": "usdCompliance@node2",
        },
    )
    try:
        outsider_read = bridge.post(
            "/pente/read",
            {
                "group_id": group["id"],
                "payment_id": payment_id,
                "approver_identity": "eurCompliance@node1",
                "reader_identity": "outsider@node3",
            },
        )
        denied = False
        outsider_error = outsider_read
    except BridgeError as exc:
        denied = True
        outsider_error = exc.message
    report["pente"] = {
        "group": group,
        "approve": approve,
        "member_read": member_read,
        "outsider_denied": denied,
        "outsider_error": outsider_error,
    }

    output = ROOT / "evidence" / "real-adapters-smoke.json"
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    failed = (
        not valid.get("valid")
        or after_revoke.get("valid") is not False
        or before_expiry.get("valid") is not True
        or after_expiry.get("valid") is not False
        or not denied
        or not member_read.get("approved")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
