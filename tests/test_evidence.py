from __future__ import annotations

from datetime import timedelta

import pytest

from agora.errors import NotFoundError, PermissionDenied, ValidationError
from agora.ids import utcnow
from tests.conftest import instruction


def _attest(app, **overrides):
    defaults = dict(
        schema_name="originating_compliance_approval",
        transaction_id="TXN-EVIDENCE-1",
        instruction_hash="0x" + "ab" * 32,
        issuing_entity="LE-EUR-BC",
        attestor="compliance@node1",
        recipient="LE-CORP-A",
        policy_version="agora-poc-2026.1",
    )
    defaults.update(overrides)
    return app.evidence.attest(**defaults)


def test_local_evidence_is_explicitly_simulated_and_verifiable(app):
    schema_uids = app.evidence.register_schemas()
    assert set(schema_uids) == {
        "payment_instruction_validation",
        "beneficiary_eligibility",
        "originating_compliance_approval",
        "fx_quote_acceptance",
        "booking_centre_settlement_confirmation",
        "final_payment_evidence",
    }
    record = _attest(app)
    assert record.mode == "SIMULATED_LOCAL"
    assert record.uid.startswith("sim-uid-")
    verified = app.evidence.verify(record.uid)
    assert verified["valid"] is True
    assert verified["backend"] == "SIMULATED_LOCAL"


def test_evidence_can_reference_a_previous_attestation(app):
    first = _attest(app)
    second = _attest(
        app,
        schema_name="beneficiary_eligibility",
        attestor="compliance@node2",
        recipient="LE-CORP-B",
        previous_uid=first.uid,
    )
    assert second.previous_uid == first.uid
    assert app.evidence.verify(second.uid)["valid"] is True


def test_evidence_revocation_requires_governance_permission(app):
    record = _attest(app)
    with pytest.raises(PermissionDenied):
        app.evidence.revoke(record.uid, "ACT-CORP-A")
    app.evidence.revoke(record.uid, "ACT-EUR-OPS")
    result = app.evidence.verify(record.uid)
    assert result["valid"] is False
    assert "revoked" in result["reasons"]


def test_attestation_expiry_is_enforced(app):
    expired_at = utcnow() - timedelta(hours=1)
    record = _attest(app, transaction_time=expired_at - timedelta(days=2))
    assert record.expires_at is not None and record.expires_at < utcnow()
    result = app.evidence.verify(record.uid)
    assert result["valid"] is False
    assert "expired" in result["reasons"]


def test_evidence_rejects_raw_markup_and_unknown_previous_reference(app):
    with pytest.raises(ValidationError):
        _attest(app, recipient="<xml>customer data</xml>")
    with pytest.raises(NotFoundError):
        _attest(app, previous_uid="sim-uid-does-not-exist")


def test_payment_evidence_chain_references_previous_attestations(funded_app):
    app = funded_app
    out = app.payments.submit(instruction(), "ACT-CORP-A")
    chain = out.payment.metadata["evidence_chain"]
    uids = [e["uid"] for e in chain]
    assert len(uids) == len(set(uids)) == 5
    for previous, current in zip(chain, chain[1:], strict=False):
        assert current["previous_uid"] == previous["uid"]
    assert app.evidence.verify(uids[-1])["valid"] is True
