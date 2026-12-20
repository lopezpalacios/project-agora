from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from agora.ids import sha256_hex
from agora.iso20022 import (
    PACS_008_001_08,
    PACS_028_001_03,
    PAIN_001_001_09,
    SUPPORTED_MESSAGE_TYPES,
    SYNTHETIC_BUSINESS_RULES_DISCLAIMER,
    SYNTHETIC_BUSINESS_RULES_PROFILE,
    ISO20022Error,
    ISO20022Service,
    ISO20022ValidationError,
    synthetic_business_validator,
)
from agora.store import Store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "iso"
E2E_ID = "AGORA-E2E-20261219-0001"
TRANSACTION_ID = "AGORA-TXN-20261219-0001"
UETR = "2b0f0f3e-6d5c-4e7a-9b1d-1f2a3b4c5d6e"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _contains_float(value: object) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_contains_float(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_float(item) for item in value)
    return False


@pytest.fixture(scope="module")
def service() -> ISO20022Service:
    return ISO20022Service()


# ---------------------------------------------------------------------------
# Official XSD coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("message_type", SUPPORTED_MESSAGE_TYPES)
def test_positive_fixture_passes_official_xsd(service: ISO20022Service, message_type: str) -> None:
    result = service.validate(fixture(f"{message_type}.valid.xml"), expected_type=message_type)

    assert result.message_type == message_type
    assert result.security_ok is True
    assert result.xml_ok is True
    assert result.routing_ok is True
    assert result.xsd_checked is True
    assert result.xsd_ok is True
    assert result.business_checked is True
    assert result.business_ok is True
    assert result.valid is True
    assert result.issues == ()
    assert result.canonical is not None
    assert result.canonical.message_type == message_type


def test_schema_files_are_local_for_every_pinned_type(service: ISO20022Service) -> None:
    assert set(SUPPORTED_MESSAGE_TYPES) == {
        "pain.001.001.09",
        "pain.002.001.10",
        "pacs.008.001.08",
        "pacs.009.001.08",
        "pacs.002.001.10",
        "pacs.004.001.09",
        "pacs.028.001.03",
        "camt.053.001.08",
    }
    for message_type in SUPPORTED_MESSAGE_TYPES:
        schema_path = service.schema_path(message_type)
        assert schema_path.is_file()
        assert schema_path.parent == Path(service.schema_dir)


# ---------------------------------------------------------------------------
# Negative cases: intended failure reason
# ---------------------------------------------------------------------------


def test_malformed_xml_is_rejected_without_xsd_validation(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_malformed.xml"))

    assert result.security_ok is True
    assert result.xml_ok is False
    assert result.xsd_checked is False
    assert result.message_type is None
    assert result.canonical is None
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["XML_MALFORMED"]
    issue = result.issues[0]
    assert issue.source == "XML"
    assert issue.path == "/"


def test_wrong_namespace_is_rejected_before_xsd(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_wrong_namespace.xml"))

    assert result.xml_ok is True
    assert result.security_ok is True
    assert result.message_type is None
    assert result.xsd_checked is False
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["UNSUPPORTED_MESSAGE_NAMESPACE"]
    issue = result.issues[0]
    assert issue.source == "ROUTING"
    assert issue.path == "/Document"
    assert "pain.001.001.03" in issue.message


def test_amount_precision_violation_fails_official_xsd(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_amount_precision.xml"))

    assert result.security_ok and result.xml_ok
    assert result.message_type == PAIN_001_001_09
    assert result.xsd_checked is True
    assert result.xsd_ok is False
    assert result.business_checked is False
    assert result.valid is False
    issue = result.issues[0]
    assert issue.source == "XSD"
    assert issue.code == "XSD_FRACTION_DIGITS"
    assert issue.path is not None and issue.path.startswith("/*")
    assert "fractionDigits" in issue.message

    # Extraction can still preserve the exact amount for rejected messages.
    assert result.canonical is not None
    assert result.canonical.amount == Decimal("12500.5012345")
    assert isinstance(result.canonical.amount, Decimal)


def test_missing_required_field_fails_official_xsd(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_missing_required_field.xml"))

    assert result.xml_ok is True
    assert result.xsd_checked is True
    assert result.xsd_ok is False
    assert result.business_checked is False
    assert result.message_type == PAIN_001_001_09
    assert result.valid is False
    issue = result.issues[0]
    assert issue.source == "XSD"
    assert issue.code == "XSD_MISSING_ELEMENT"
    assert "InitgPty" in issue.message
    assert issue.path is not None and issue.path.startswith("/*")

    # Message-level identity is still available for audit/correlation.
    assert result.canonical is not None
    assert result.canonical.message_id == "AGORA-PAIN001-0001"
    assert result.canonical.transaction_id == E2E_ID


def test_xxe_doctype_is_rejected_before_parsing(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_xxe_doctype.xml"))

    assert result.security_ok is False
    assert result.xml_ok is False
    assert result.xsd_checked is False
    assert result.valid is False
    assert result.canonical is None
    assert [issue.code for issue in result.issues] == ["XML_DOCTYPE_FORBIDDEN"]
    assert result.issues[0].source == "SECURITY"
    # The external entity must not have been resolved into the result.
    assert "root:" not in json.dumps(result.as_dict())


def test_xxe_never_reads_a_local_external_entity(service: ISO20022Service, tmp_path: Path) -> None:
    secret = tmp_path / "agora-xxe-secret.txt"
    secret.write_text("AGORA-XXE-SECRET-42", encoding="utf-8")
    xml = fixture("pain.001.001.09.valid.xml").replace(
        "<MsgId>AGORA-PAIN001-0001</MsgId>",
        "<MsgId>&xxe;</MsgId>",
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<!DOCTYPE Document [ <!ENTITY xxe SYSTEM "file://{secret}"> ]>\n' + xml.split("\n", 1)[1]
    )

    result = service.validate(xml)

    assert result.valid is False
    assert result.security_ok is False
    assert result.canonical is None
    assert "AGORA-XXE-SECRET-42" not in json.dumps(result.as_dict())


def test_zero_amount_fails_synthetic_business_rule(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_business_rule.xml"))

    assert result.security_ok and result.xml_ok
    assert result.xsd_checked is True and result.xsd_ok is True
    assert result.business_checked is True
    assert result.business_ok is False
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["BUSINESS_AMOUNT_NOT_POSITIVE"]
    issue = result.issues[0]
    assert issue.source == "BUSINESS"
    assert issue.path == "/canonical/amount"
    assert result.canonical is not None
    assert result.canonical.amount == Decimal("0.00")

    # The default checks are explicitly labelled synthetic, not scheme rules.
    assert result.business_rule_profile == SYNTHETIC_BUSINESS_RULES_PROFILE
    assert result.business_rules_synthetic is True
    assert result.business_rules_disclaimer == SYNTHETIC_BUSINESS_RULES_DISCLAIMER
    assert "not official" in result.business_rules_disclaimer.lower()
    assert result.as_dict()["official_scheme_validation"] is False


def test_currency_scale_business_failure_preserves_exact_amount(service: ISO20022Service) -> None:
    result = service.validate(fixture("negative_currency_scale.xml"))

    assert result.xsd_checked is True and result.xsd_ok is True
    assert result.business_checked is True and result.business_ok is False
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["BUSINESS_CURRENCY_SCALE"]
    assert result.issues[0].source == "BUSINESS"
    assert result.canonical is not None
    assert result.canonical.amount == Decimal("12500.123")
    assert isinstance(result.canonical.amount, Decimal)
    assert result.canonical.currency == "EUR"


def test_missing_correlation_reference_fails_synthetic_business_rule(
    service: ISO20022Service,
) -> None:
    result = service.validate(fixture("negative_missing_correlation.xml"))

    assert result.message_type == PACS_028_001_03
    assert result.xsd_checked is True and result.xsd_ok is True
    assert result.business_checked is True and result.business_ok is False
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["BUSINESS_CORRELATION_REFERENCE_REQUIRED"]
    assert result.issues[0].source == "BUSINESS"
    assert result.canonical is not None
    assert result.canonical.original_message_id is None
    assert result.canonical.transaction_id is None
    assert result.canonical.end_to_end_id is None


# ---------------------------------------------------------------------------
# Canonical extraction: exact Decimal amounts and complete fields
# ---------------------------------------------------------------------------


def test_pain001_canonical_extraction(service: ISO20022Service) -> None:
    result = service.validate(fixture("pain.001.001.09.valid.xml"), expected_type=PAIN_001_001_09)
    canonical = result.canonical
    assert canonical is not None

    assert canonical.message_type == PAIN_001_001_09
    assert canonical.family == "pain"
    assert canonical.message_id == "AGORA-PAIN001-0001"
    assert canonical.creation_timestamp == "2026-12-19T10:00:00Z"
    assert canonical.transaction_id == E2E_ID
    assert canonical.end_to_end_id == E2E_ID
    assert canonical.instr_id == "AGORA-INSTR-0001"
    assert canonical.uetr == UETR

    assert canonical.debtor.name == "SYNTHETIC CORPORATE A"
    assert canonical.debtor.account == "DE89370400440532013000"
    assert canonical.debtor.account_scheme == "IBAN"
    assert canonical.debtor.agent_bic == "DEUTDEFFXXX"
    assert canonical.creditor.name == "SYNTHETIC CORPORATE D"
    assert canonical.creditor.account == "FR7630006000011234567890189"
    assert canonical.creditor.account_scheme == "IBAN"
    assert canonical.creditor.agent_bic == "BNPAFRPPXXX"

    assert canonical.currency == "EUR"
    assert canonical.amount == Decimal("12500.50")
    assert isinstance(canonical.amount, Decimal)
    assert str(canonical.amount) == "12500.50"
    assert canonical.settlement_date == "2026-12-20"
    assert canonical.remittance_info == ("SYNTHETIC INVOICE 2026-0001",)
    assert canonical.transaction_count == 1
    assert len(canonical.transactions) == 1
    assert canonical.transactions[0].amount == Decimal("12500.50")
    assert canonical.accounts == (
        "DE89370400440532013000",
        "FR7630006000011234567890189",
    )

    data = canonical.as_dict()
    assert data["amount"] == "12500.50"
    assert isinstance(data["amount"], str)
    assert _contains_float(data) is False
    assert json.loads(json.dumps(data))["amount"] == "12500.50"


def test_pacs008_canonical_extraction(service: ISO20022Service) -> None:
    result = service.validate(fixture("pacs.008.001.08.valid.xml"), expected_type=PACS_008_001_08)
    canonical = result.canonical
    assert canonical is not None

    assert canonical.message_id == "AGORA-PACS008-0001"
    assert canonical.creation_timestamp == "2026-12-19T10:10:00Z"
    assert canonical.transaction_id == TRANSACTION_ID
    assert canonical.end_to_end_id == E2E_ID
    assert canonical.instr_id == "AGORA-INSTR-0001"
    assert canonical.uetr == UETR
    assert canonical.currency == "EUR"
    assert canonical.amount == Decimal("12500.50")
    assert isinstance(canonical.amount, Decimal)
    assert canonical.settlement_date == "2026-12-20"
    assert canonical.debtor.name == "SYNTHETIC CORPORATE A"
    assert canonical.debtor.account == "DE89370400440532013000"
    assert canonical.creditor.name == "SYNTHETIC CORPORATE D"
    assert canonical.creditor.account == "FR7630006000011234567890189"
    assert canonical.remittance_info == ("SYNTHETIC INVOICE 2026-0001",)
    assert canonical.transaction_count == 1
    assert "AGORA-PMTINF-0001" not in canonical.references
    assert TRANSACTION_ID in canonical.references
    assert E2E_ID in canonical.references
    assert UETR in canonical.references
    assert _contains_float(canonical.as_dict()) is False


def test_all_eight_positive_messages_share_the_same_deterministic_correlation(
    service: ISO20022Service,
) -> None:
    results = [
        service.validate(fixture(f"{message_type}.valid.xml"), expected_type=message_type)
        for message_type in SUPPORTED_MESSAGE_TYPES
    ]

    assert all(result.valid for result in results)
    correlation_ids = {result.correlation_id for result in results}
    assert len(correlation_ids) == 1
    correlation_id = next(iter(correlation_ids))
    assert correlation_id.startswith("CORR-")
    assert len(correlation_id) == 29  # "CORR-" + 24 hex characters
    assert correlation_id == correlation_id.upper()
    assert {result.correlation_anchor for result in results} == {E2E_ID}

    # Deterministic across repeated validation.
    repeated = service.validate(fixture("pain.001.001.09.valid.xml"))
    assert repeated.correlation_id == correlation_id


def test_parse_returns_canonical_and_raises_on_business_failure(service: ISO20022Service) -> None:
    canonical = service.parse(fixture("pain.001.001.09.valid.xml"), expected_type=PAIN_001_001_09)
    assert canonical.amount == Decimal("12500.50")
    assert canonical.currency == "EUR"

    with pytest.raises(ISO20022ValidationError) as excinfo:
        service.parse(fixture("negative_missing_correlation.xml"))
    assert excinfo.value.result.valid is False
    assert [issue.code for issue in excinfo.value.issues] == ["BUSINESS_CORRELATION_REFERENCE_REQUIRED"]


# ---------------------------------------------------------------------------
# Business-validator hook
# ---------------------------------------------------------------------------


def test_custom_business_validator_hook_is_called_and_can_reject() -> None:
    calls: list[tuple[str, Decimal | None]] = []

    def validator(message_type: str, canonical):
        calls.append((message_type, canonical.amount))
        if canonical.amount is not None and canonical.amount > Decimal("10000"):
            return [
                {
                    "code": "CUSTOM_EXPOSURE_LIMIT",
                    "message": "amount exceeds the caller's synthetic exposure limit",
                    "path": "/canonical/amount",
                }
            ]
        return []

    custom_service = ISO20022Service(business_validator=validator)
    result = custom_service.validate(fixture("pain.001.001.09.valid.xml"))

    assert calls == [(PAIN_001_001_09, Decimal("12500.50"))]
    assert result.xsd_ok is True
    assert result.business_checked is True
    assert result.business_ok is False
    assert result.valid is False
    assert [issue.code for issue in result.issues] == ["CUSTOM_EXPOSURE_LIMIT"]
    assert result.issues[0].source == "BUSINESS"
    assert result.issues[0].path == "/canonical/amount"
    assert result.business_rules_synthetic is False
    assert result.business_rule_profile == "CUSTOM:validator"
    assert result.business_rules_disclaimer is None


def test_custom_validator_replaces_synthetic_defaults() -> None:
    custom_service = ISO20022Service(business_validator=lambda message_type, canonical: [])

    result = custom_service.validate(fixture("negative_business_rule.xml"))

    # The synthetic "amount > 0" check is intentionally replaced by the hook.
    assert result.xsd_ok is True
    assert result.business_checked is True
    assert result.business_ok is True
    assert result.valid is True
    assert result.business_rules_synthetic is False
    assert result.business_rule_profile == "CUSTOM:<lambda>"


def test_custom_validator_can_compose_with_the_synthetic_checks() -> None:
    def composed(message_type: str, canonical):
        issues = synthetic_business_validator(message_type, canonical)
        issues.append({"code": "CUSTOM_NOTE", "message": "caller note", "severity": "WARNING"})
        return issues

    custom_service = ISO20022Service(business_validator=composed)
    result = custom_service.validate(fixture("negative_business_rule.xml"))

    codes = [issue.code for issue in result.issues]
    assert "BUSINESS_AMOUNT_NOT_POSITIVE" in codes
    assert "CUSTOM_NOTE" in codes
    assert result.business_ok is False
    # Warnings alone do not make a valid result, but must not be discarded.
    assert any(issue.severity == "WARNING" for issue in result.issues)


def test_custom_validator_exception_is_reported_as_processing_failure() -> None:
    def broken(message_type: str, canonical):
        raise RuntimeError("validator unavailable")

    custom_service = ISO20022Service(business_validator=broken)
    result = custom_service.validate(fixture("pain.001.001.09.valid.xml"))

    assert result.valid is False
    assert result.business_checked is True
    assert result.business_ok is False
    assert [issue.code for issue in result.issues] == ["BUSINESS_VALIDATOR_ERROR"]
    assert result.issues[0].source == "PROCESSING"


# ---------------------------------------------------------------------------
# Store ingestion, lifecycle and retrieval
# ---------------------------------------------------------------------------


def test_ingest_persists_lifecycle_and_retrieves_by_transaction_id(tmp_path: Path) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)
    xml = fixture("pain.001.001.09.valid.xml")

    result = iso.ingest_pain001(xml, "OUTBOUND")

    assert result.accepted is True
    assert result.status == "VALIDATED"
    assert result.stored is True
    assert result.reused_existing is False
    assert result.direction == "OUTBOUND"
    assert result.message_type == PAIN_001_001_09
    assert result.msg_id == "AGORA-PAIN001-0001"
    assert result.transaction_id == E2E_ID
    assert result.correlation_id.startswith("CORR-")
    assert result.canonical is not None
    assert result.record_id.startswith("ISO-")

    row = store.query_one("SELECT * FROM iso_messages WHERE id=?", (result.record_id,))
    assert row is not None
    assert row["status"] == "VALIDATED"
    assert row["msg_type"] == PAIN_001_001_09
    assert row["msg_id"] == "AGORA-PAIN001-0001"
    assert row["transaction_id"] == E2E_ID
    assert row["direction"] == "OUTBOUND"
    assert row["payload_xml"] == xml
    assert row["created_at"].endswith("Z")
    validation = json.loads(row["validation_json"])
    assert validation["valid"] is True
    assert validation["business_rule_profile"] == SYNTHETIC_BUSINESS_RULES_PROFILE
    assert validation["official_scheme_validation"] is False
    assert validation["correlation_id"] == result.correlation_id
    assert validation["lifecycle"]["initial_status"] == "RECEIVED"
    assert validation["lifecycle"]["final_status"] == "VALIDATED"
    assert validation["lifecycle"]["terminal"] is True
    assert [event["status"] for event in validation["lifecycle"]["events"]] == [
        "RECEIVED",
        "VALIDATED",
    ]
    assert validation["canonical"]["amount"] == "12500.50"

    stored = iso.get_message(result.record_id)
    assert stored is not None
    assert stored.id == result.record_id
    assert stored.status == "VALIDATED"
    assert stored.valid is True
    assert stored.correlation_id == result.correlation_id
    assert stored.payload_xml == xml

    by_transaction = iso.get_by_transaction_id(E2E_ID)
    assert [message.id for message in by_transaction] == [result.record_id]
    assert iso.get_by_message_id("AGORA-PAIN001-0001")[0].id == result.record_id
    assert iso.get_by_correlation_id(result.correlation_id)[0].id == result.record_id
    assert iso.get_by_end_to_end_id(E2E_ID)[0].id == result.record_id
    assert iso.get_by_reference(E2E_ID)[0].id == result.record_id
    assert iso.get_by_reference("DE89370400440532013000")[0].id == result.record_id

    lifecycle = iso.get_lifecycle(result.record_id)
    assert lifecycle is not None
    assert lifecycle.status == "VALIDATED"
    assert lifecycle.terminal is True
    assert lifecycle.allowed_transitions == ()
    assert lifecycle.valid is True
    assert lifecycle.correlation_id == result.correlation_id
    assert iso.check_lifecycle(result.record_id) is True
    assert iso.check_lifecycle(result.record_id, "validated") is True
    assert iso.check_lifecycle(result.record_id, "REJECTED") is False
    assert iso.check_lifecycle("ISO-DOES-NOT-EXIST") is False
    assert iso.get_lifecycle("ISO-DOES-NOT-EXIST") is None


def test_ingest_is_idempotent_but_direction_is_part_of_the_record_key(tmp_path: Path) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)
    xml = fixture("pain.001.001.09.valid.xml")

    first = iso.ingest(xml, "OUTBOUND", expected_type=PAIN_001_001_09)
    second = iso.ingest(xml, "outbound", expected_type=PAIN_001_001_09)

    assert first.reused_existing is False
    assert second.reused_existing is True
    assert second.record_id == first.record_id
    assert second.correlation_id == first.correlation_id
    assert len(iso.list_messages()) == 1
    assert len(store.query_all("SELECT id FROM iso_messages")) == 1

    inbound = iso.ingest(xml, "INBOUND")
    assert inbound.record_id != first.record_id
    assert inbound.direction == "INBOUND"
    assert inbound.correlation_id == first.correlation_id
    assert len(iso.list_messages()) == 2
    assert {message.correlation_id for message in iso.list_messages()} == {first.correlation_id}


def test_all_eight_message_types_ingest_and_associate_by_correlation(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)
    results = [
        iso.ingest(fixture(f"{message_type}.valid.xml"), "INBOUND")
        for message_type in SUPPORTED_MESSAGE_TYPES
    ]

    assert all(result.accepted for result in results)
    assert all(result.status == "VALIDATED" for result in results)
    assert all(result.stored for result in results)
    assert {result.correlation_id for result in results} == {results[0].correlation_id}
    assert len(iso.list_messages()) == 8
    assert {message.msg_type for message in iso.list_messages()} == set(SUPPORTED_MESSAGE_TYPES)

    by_correlation = iso.get_by_correlation_id(results[0].correlation_id)
    assert len(by_correlation) == 8
    assert {message.msg_type for message in by_correlation} == set(SUPPORTED_MESSAGE_TYPES)

    by_end_to_end = iso.get_by_end_to_end_id(E2E_ID)
    assert len(by_end_to_end) == 8

    # pain.001/pain.002 fall back to the end-to-end id, the pacs/camt messages
    # use the TxId (and camt.053 includes both).
    assert {message.msg_type for message in iso.get_by_transaction_id(E2E_ID)} == {
        "pain.001.001.09",
        "pain.002.001.10",
    }
    assert {message.msg_type for message in iso.get_by_transaction_id(TRANSACTION_ID)} == {
        "pacs.008.001.08",
        "pacs.009.001.08",
        "pacs.002.001.10",
        "pacs.004.001.09",
        "pacs.028.001.03",
        "camt.053.001.08",
    }


def test_business_rejection_is_persisted_with_rejected_lifecycle(tmp_path: Path) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)

    result = iso.ingest(fixture("negative_business_rule.xml"), "OUTBOUND")

    assert result.accepted is False
    assert result.stored is True
    assert result.status == "REJECTED"
    assert result.transaction_id == E2E_ID
    assert result.msg_id == "AGORA-PAIN001-0001"
    assert result.canonical is not None
    assert result.canonical.amount == Decimal("0.00")
    assert [issue.code for issue in result.validation.issues] == ["BUSINESS_AMOUNT_NOT_POSITIVE"]

    stored = iso.get_message(result.record_id)
    assert stored is not None
    assert stored.status == "REJECTED"
    assert stored.valid is False
    lifecycle = iso.get_lifecycle(result.record_id)
    assert lifecycle is not None
    assert lifecycle.status == "REJECTED"
    assert lifecycle.terminal is True
    assert lifecycle.valid is False
    assert lifecycle.issue_codes == ("BUSINESS_AMOUNT_NOT_POSITIVE",)
    assert iso.check_lifecycle(result.record_id, "REJECTED") is True
    assert iso.check_lifecycle(result.record_id, "VALIDATED") is False

    row = store.query_one("SELECT * FROM iso_messages WHERE id=?", (result.record_id,))
    assert row is not None
    assert row["status"] == "REJECTED"
    validation = json.loads(row["validation_json"])
    assert validation["business_ok"] is False
    assert validation["xsd_ok"] is True
    assert validation["issues"][0]["code"] == "BUSINESS_AMOUNT_NOT_POSITIVE"


def test_malformed_and_security_rejections_are_audited(tmp_path: Path) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)

    malformed = iso.ingest(fixture("negative_malformed.xml"), "INBOUND")
    xxe = iso.ingest(fixture("negative_xxe_doctype.xml"), "INBOUND")

    for result, expected_code in (
        (malformed, "XML_MALFORMED"),
        (xxe, "XML_DOCTYPE_FORBIDDEN"),
    ):
        assert result.accepted is False
        assert result.stored is True
        assert result.status == "REJECTED"
        assert result.message_type == "unknown"
        assert result.msg_id is None
        assert result.transaction_id is None
        assert [issue.code for issue in result.validation.issues] == [expected_code]
        assert result.validation.xsd_checked is False

    assert len(iso.list_messages()) == 2
    assert {message.status for message in iso.list_messages()} == {"REJECTED"}
    assert {message.msg_type for message in iso.list_messages()} == {"unknown"}
    assert iso.get_message(xxe.record_id) is not None


def test_expected_type_mismatch_is_rejected(tmp_path: Path) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store)

    result = iso.ingest_pain001(fixture("pacs.008.001.08.valid.xml"), "INBOUND")

    assert result.accepted is False
    assert result.status == "REJECTED"
    assert result.message_type == PACS_008_001_08
    assert [issue.code for issue in result.validation.issues] == ["UNEXPECTED_MESSAGE_TYPE"]
    assert result.validation.routing_ok is False
    assert result.validation.xsd_ok is True


def test_unavailable_xsd_is_a_processing_failure_not_a_network_fallback(
    tmp_path: Path,
) -> None:
    store = Store(tmp_path / "iso.db")
    iso = ISO20022Service(store=store, schema_dir=tmp_path / "missing-schemas")

    result = iso.ingest(fixture("pain.001.001.09.valid.xml"), "INBOUND")

    assert result.accepted is False
    assert result.status == "FAILED"
    assert result.validation.xsd_checked is False
    assert [issue.code for issue in result.validation.issues] == ["XSD_SCHEMA_UNAVAILABLE"]
    assert result.validation.issues[0].source == "PROCESSING"
    assert iso.check_lifecycle(result.record_id, "FAILED") is True
    assert iso.check_lifecycle(result.record_id, "VALIDATED") is False


def test_validation_and_parsing_work_without_a_store() -> None:
    iso = ISO20022Service()
    result = iso.validate(fixture("camt.053.001.08.valid.xml"))

    assert result.valid is True
    assert result.canonical is not None
    assert result.canonical.message_id == "AGORA-CAMT053-0001"
    assert result.canonical.transaction_id == TRANSACTION_ID
    assert result.canonical.end_to_end_id == E2E_ID
    assert result.canonical.amount == Decimal("12500.50")
    assert result.canonical.accounts == ("DE89370400440532013000",)
    assert result.valid is True

    with pytest.raises(ISO20022Error) as excinfo:
        iso.get_by_transaction_id(TRANSACTION_ID)
    assert "no Store" in str(excinfo.value)


def test_record_id_and_payload_hash_are_deterministic() -> None:
    xml = fixture("pain.001.001.09.valid.xml")
    iso = ISO20022Service()

    first = iso.ingest(xml, "OUTBOUND")
    second = iso.ingest(xml, "OUTBOUND")

    expected_record_id = "ISO-" + sha256_hex(f"OUTBOUND:{sha256_hex(xml.encode('utf-8'))}")[2:22].upper()
    assert first.record_id == expected_record_id
    assert second.record_id == expected_record_id
    assert first.stored is False
    assert first.reused_existing is False
    assert second.stored is False
    assert second.reused_existing is False
