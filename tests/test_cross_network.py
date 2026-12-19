from __future__ import annotations

from datetime import timedelta

import pytest

from agora.cross_network import CrossNetworkError, CrossNetworkHarness


def _envelope(
    harness, *, destination="USD-NET", message_id="", nonce="", payload=None, source_tx_ref="SRC-TX-1"
):
    payload = payload or {"amount_minor": 100_00, "currency": "EUR"}
    if source_tx_ref not in harness.networks["EUR-NET"].transactions:
        harness.record_source_transaction("EUR-NET", source_tx_ref, payload)
    envelope = harness.create_envelope(
        source_network="EUR-NET",
        destination_network=destination,
        message_type="SETTLEMENT_INSTRUCTION",
        sender_identity="CORP-A@EUR-NET",
        correlation_id="XN-CORR-1",
        payload=payload,
        source_tx_ref=source_tx_ref,
        timeout_seconds=60,
    )
    updates = {}
    if message_id:
        updates["message_id"] = message_id
    if nonce:
        updates["nonce"] = nonce
    if updates:
        envelope = envelope.model_copy(update=updates)
        envelope.signature = harness.networks["EUR-NET"].sign(
            envelope.model_dump(mode="json", exclude={"signature"})
        )
    return envelope


def test_signed_envelope_is_delivered_once_and_receipt_is_signed():
    harness = CrossNetworkHarness()
    calls = []
    harness.register_processor(
        "SETTLEMENT_INSTRUCTION", lambda env: calls.append(env.message_id) or {"accepted": True}
    )
    envelope = _envelope(harness)
    receipt = harness.deliver(envelope)
    assert receipt.status == "DELIVERED"
    assert harness.verify_receipt(receipt) is True
    assert calls == [envelope.message_id]
    duplicate = harness.deliver(envelope)
    assert duplicate.status == "DUPLICATE"
    assert calls == [envelope.message_id]
    assert len(harness.inbox("USD-NET")) == 1


def test_tampering_and_wrong_network_are_rejected():
    harness = CrossNetworkHarness()
    envelope = _envelope(harness)
    tampered = envelope.model_copy(update={"payload": {**envelope.payload, "amount_minor": 1}})
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(tampered)
    assert exc.value.code == "BAD_SIGNATURE"
    wrong = envelope.model_copy(update={"destination_network": "CHF-NET"})
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(wrong)
    assert exc.value.code == "UNKNOWN_NETWORK"


def test_expired_envelope_is_rejected_and_retry_protocol_is_stateless_about_time():
    harness = CrossNetworkHarness()
    envelope = _envelope(harness)
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(envelope, now=envelope.deadline + timedelta(seconds=1))
    assert exc.value.code == "ENVELOPE_EXPIRED"
    assert harness.inbox("USD-NET") == []
    # A retry inside the deadline still works; the expired delivery left no state.
    assert harness.deliver(envelope).status == "DELIVERED"


def test_nonce_replay_and_message_id_conflict_are_rejected():
    harness = CrossNetworkHarness()
    first = _envelope(harness, nonce="fixed-nonce")
    harness.deliver(first)
    conflict = _envelope(
        harness,
        message_id=first.message_id,
        nonce="different-nonce",
        payload={"amount_minor": 1},
        source_tx_ref="SRC-TX-2",
    )
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(conflict)
    assert exc.value.code == "MESSAGE_ID_CONFLICT"
    replay = _envelope(
        harness,
        message_id="XN-NEW-MESSAGE",
        nonce="fixed-nonce",
        payload=first.payload,
        source_tx_ref="SRC-TX-3",
    )
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(replay)
    assert exc.value.code == "NONCE_REPLAY"


def test_source_transaction_proof_must_be_final_and_bound():
    harness = CrossNetworkHarness()
    missing = harness.create_envelope(
        source_network="EUR-NET",
        destination_network="USD-NET",
        message_type="SETTLEMENT_INSTRUCTION",
        sender_identity="CORP-A@EUR-NET",
        correlation_id="XN-CORR-MISSING",
        payload={"amount_minor": 1},
        source_tx_ref="UNKNOWN",
    )
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(missing)
    assert exc.value.code == "SOURCE_TX_BINDING_MISMATCH" or exc.value.code == "SOURCE_TX_UNKNOWN"
    harness.record_source_transaction("EUR-NET", "SRC-PENDING", {"amount_minor": 2}, finalized=False)
    pending = harness.create_envelope(
        source_network="EUR-NET",
        destination_network="USD-NET",
        message_type="SETTLEMENT_INSTRUCTION",
        sender_identity="CORP-A@EUR-NET",
        correlation_id="XN-CORR-PENDING",
        payload={"amount_minor": 2},
        source_tx_ref="SRC-PENDING",
    )
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(pending)
    assert exc.value.code == "SOURCE_TX_NOT_FINAL"


def test_recovery_after_destination_processing_failure_is_retryable():
    harness = CrossNetworkHarness()
    attempts = {"n": 0}

    def flaky_processor(_env):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("simulated destination outage")
        return {"accepted": True}

    harness.register_processor("SETTLEMENT_INSTRUCTION", flaky_processor)
    envelope = _envelope(harness)
    with pytest.raises(CrossNetworkError) as exc:
        harness.deliver(envelope)
    assert exc.value.code == "PROCESSOR_FAILED"
    receipt = harness.deliver(envelope)
    assert receipt.status == "DELIVERED"
    assert attempts["n"] == 2
    assert len(harness.inbox("USD-NET")) == 1
