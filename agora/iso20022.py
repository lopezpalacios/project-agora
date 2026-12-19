"""ISO 20022 gateway for Project Agora.

The gateway validates eight pinned ISO 20022 message versions against the
official XSDs stored under ``schemas/iso20022`` (see ``PROVENANCE.md`` for the
source URLs, retrieval date, byte sizes and SHA-256 digests), extracts a
canonical payment representation and records ingestion lifecycle information in
the ``iso_messages`` table.

Only XML parsing, XSD validation and extraction use the official schemas.  The
default business checks in this module are **SYNTHETIC Agora proof-of-concept
checks**.  They are not official ISO 20022 scheme rulebooks, market-practice
guidelines or clearing-system validation rules.  Callers can supply their own
``BusinessValidator`` callable; a supplied validator replaces the synthetic
default.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from lxml import etree

from agora.ids import canonical_json, isoformat_utc, parse_utc, sha256_hex, utcnow

if TYPE_CHECKING:  # pragma: no cover - import used only by type checkers
    from agora.store import Store

# ---------------------------------------------------------------------------
# Pinned message versions and schemas
# ---------------------------------------------------------------------------

PAIN_001_001_09 = "pain.001.001.09"
PAIN_002_001_10 = "pain.002.001.10"
PACS_008_001_08 = "pacs.008.001.08"
PACS_009_001_08 = "pacs.009.001.08"
PACS_002_001_10 = "pacs.002.001.10"
PACS_004_001_09 = "pacs.004.001.09"
PACS_028_001_03 = "pacs.028.001.03"
CAMT_053_001_08 = "camt.053.001.08"

SUPPORTED_MESSAGE_TYPES: tuple[str, ...] = (
    PAIN_001_001_09,
    PAIN_002_001_10,
    PACS_008_001_08,
    PACS_009_001_08,
    PACS_002_001_10,
    PACS_004_001_09,
    PACS_028_001_03,
    CAMT_053_001_08,
)

MESSAGE_NAMESPACES: Mapping[str, str] = {
    message_type: f"urn:iso:std:iso:20022:tech:xsd:{message_type}" for message_type in SUPPORTED_MESSAGE_TYPES
}
MESSAGE_TYPE_BY_NAMESPACE: Mapping[str, str] = {
    namespace: message_type for message_type, namespace in MESSAGE_NAMESPACES.items()
}

DEFAULT_SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas" / "iso20022"
UNKNOWN_MESSAGE_TYPE = "unknown"

# Sources used on validation issues.  They let callers distinguish official XSD
# failures from the synthetic business checks and from gateway/security errors.
SOURCE_SECURITY = "SECURITY"
SOURCE_XML = "XML"
SOURCE_ROUTING = "ROUTING"
SOURCE_XSD = "XSD"
SOURCE_BUSINESS = "BUSINESS"
SOURCE_PROCESSING = "PROCESSING"

# Lifecycle states persisted in iso_messages.status and in validation_json.
LIFECYCLE_RECEIVED = "RECEIVED"
LIFECYCLE_VALIDATED = "VALIDATED"
LIFECYCLE_REJECTED = "REJECTED"
LIFECYCLE_FAILED = "FAILED"
TERMINAL_STATUSES = frozenset({LIFECYCLE_VALIDATED, LIFECYCLE_REJECTED, LIFECYCLE_FAILED})
LIFECYCLE_TRANSITIONS: Mapping[str, tuple[str, ...]] = {
    LIFECYCLE_RECEIVED: (LIFECYCLE_VALIDATED, LIFECYCLE_REJECTED, LIFECYCLE_FAILED),
    LIFECYCLE_VALIDATED: (),
    LIFECYCLE_REJECTED: (),
    LIFECYCLE_FAILED: (),
}

# Synthetic business-rule profile metadata.
SYNTHETIC_BUSINESS_RULES_PROFILE = "SYNTHETIC_AGORA_POC"
SYNTHETIC_BUSINESS_RULES_DISCLAIMER = (
    "SYNTHETIC Agora proof-of-concept business checks only. They are not official "
    "ISO 20022 scheme rulebooks, market-practice guidelines or clearing-system rules."
)

# Synthetic checks that require an amount/currency or a correlation anchor.
AMOUNT_REQUIRED_MESSAGE_TYPES = frozenset(
    {PAIN_001_001_09, PACS_008_001_08, PACS_009_001_08, PACS_004_001_09}
)
TRANSACTION_CORRELATION_MESSAGE_TYPES = frozenset({PAIN_001_001_09, PACS_008_001_08, PACS_009_001_08})
REFERENCE_CORRELATION_MESSAGE_TYPES = frozenset(
    {PAIN_002_001_10, PACS_002_001_10, PACS_004_001_09, PACS_028_001_03}
)
ACCOUNT_OR_REFERENCE_CORRELATION_MESSAGE_TYPES = frozenset({CAMT_053_001_08})

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ValidationIssue:
    """One structured validation issue.

    ``path`` is the XPath reported by libxml2 for XSD failures and a short
    canonical path (for example ``/canonical/amount``) for business failures.
    """

    code: str
    message: str
    path: str | None = None
    source: str = SOURCE_BUSINESS
    severity: str = "ERROR"
    line: int | None = None
    column: int | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "path": self.path,
            "source": self.source,
            "severity": self.severity,
            "line": self.line,
            "column": self.column,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class Party:
    """A debtor, creditor or financial institution extracted from a message."""

    name: str | None = None
    account: str | None = None
    account_scheme: str | None = None
    agent_bic: str | None = None
    country: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "account": self.account,
            "account_scheme": self.account_scheme,
            "agent_bic": self.agent_bic,
            "country": self.country,
        }


@dataclass(frozen=True)
class CanonicalTransaction:
    """Canonical view of one transaction/entry inside a message."""

    transaction_id: str | None = None
    end_to_end_id: str | None = None
    instr_id: str | None = None
    uetr: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    settlement_date: str | None = None
    debtor: Party = field(default_factory=Party)
    creditor: Party = field(default_factory=Party)
    remittance_info: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    status: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "transaction_id": self.transaction_id,
            "end_to_end_id": self.end_to_end_id,
            "instr_id": self.instr_id,
            "uetr": self.uetr,
            "amount": str(self.amount) if self.amount is not None else None,
            "currency": self.currency,
            "settlement_date": self.settlement_date,
            "debtor": self.debtor.as_dict(),
            "creditor": self.creditor.as_dict(),
            "remittance_info": list(self.remittance_info),
            "references": list(self.references),
            "accounts": list(self.accounts),
            "status": self.status,
        }


@dataclass(frozen=True)
class CanonicalPayment:
    """Message-level canonical payment view.

    The flat payment fields refer to the first extracted transaction.  All
    transactions are retained in :attr:`transactions`, with
    :attr:`transaction_count` giving the number found.  Amounts are always
    :class:`~decimal.Decimal` and are serialized as exact strings by
    :meth:`as_dict`; money is never represented as a float.
    """

    message_type: str
    message_id: str | None
    creation_timestamp: str | None
    family: str
    transaction_id: str | None = None
    end_to_end_id: str | None = None
    instr_id: str | None = None
    uetr: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    debtor: Party = field(default_factory=Party)
    creditor: Party = field(default_factory=Party)
    settlement_date: str | None = None
    remittance_info: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    accounts: tuple[str, ...] = ()
    original_message_id: str | None = None
    original_message_name: str | None = None
    status: str | None = None
    transaction_count: int = 0
    transactions: tuple[CanonicalTransaction, ...] = ()
    correlation_anchor: str = ""
    correlation_id: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "message_type": self.message_type,
            "message_id": self.message_id,
            "creation_timestamp": self.creation_timestamp,
            "family": self.family,
            "transaction_id": self.transaction_id,
            "end_to_end_id": self.end_to_end_id,
            "instr_id": self.instr_id,
            "uetr": self.uetr,
            "amount": str(self.amount) if self.amount is not None else None,
            "currency": self.currency,
            "debtor": self.debtor.as_dict(),
            "creditor": self.creditor.as_dict(),
            "settlement_date": self.settlement_date,
            "remittance_info": list(self.remittance_info),
            "references": list(self.references),
            "accounts": list(self.accounts),
            "original_message_id": self.original_message_id,
            "original_message_name": self.original_message_name,
            "status": self.status,
            "transaction_count": self.transaction_count,
            "transactions": [transaction.as_dict() for transaction in self.transactions],
            "correlation_anchor": self.correlation_anchor,
            "correlation_id": self.correlation_id,
        }


@dataclass(frozen=True)
class ValidationResult:
    """Result of security, XML, XSD, extraction and business validation."""

    message_type: str | None
    expected_message_type: str | None
    security_ok: bool
    xml_ok: bool
    routing_ok: bool
    xsd_checked: bool
    xsd_ok: bool
    business_checked: bool
    business_ok: bool
    issues: tuple[ValidationIssue, ...]
    canonical: CanonicalPayment | None
    payload_sha256: str
    correlation_anchor: str
    correlation_id: str
    business_rule_profile: str
    business_rules_synthetic: bool
    business_rules_disclaimer: str | None

    @property
    def valid(self) -> bool:
        """True only when every validation stage actually ran and passed."""

        return (
            self.security_ok
            and self.xml_ok
            and self.routing_ok
            and self.xsd_checked
            and self.xsd_ok
            and self.business_checked
            and self.business_ok
        )

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """Only ERROR-severity issues (warnings from custom validators are kept)."""

        return tuple(issue for issue in self.issues if issue.severity.upper() == "ERROR")

    def as_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "message_type": self.message_type,
            "expected_message_type": self.expected_message_type,
            "security_ok": self.security_ok,
            "xml_ok": self.xml_ok,
            "routing_ok": self.routing_ok,
            "xsd_checked": self.xsd_checked,
            "xsd_ok": self.xsd_ok,
            "business_checked": self.business_checked,
            "business_ok": self.business_ok,
            "issues": [issue.as_dict() for issue in self.issues],
            "canonical": self.canonical.as_dict() if self.canonical is not None else None,
            "payload_sha256": self.payload_sha256,
            "correlation_anchor": self.correlation_anchor,
            "correlation_id": self.correlation_id,
            "business_rule_profile": self.business_rule_profile,
            "business_rules_synthetic": self.business_rules_synthetic,
            "business_rules_disclaimer": self.business_rules_disclaimer,
            "official_scheme_validation": False,
        }


@dataclass(frozen=True)
class IngestResult:
    """Structured result returned by :meth:`ISO20022Service.ingest`."""

    record_id: str
    stored: bool
    reused_existing: bool
    accepted: bool
    status: str
    direction: str
    message_type: str
    msg_id: str | None
    transaction_id: str | None
    correlation_id: str
    canonical: CanonicalPayment | None
    validation: ValidationResult

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "stored": self.stored,
            "reused_existing": self.reused_existing,
            "accepted": self.accepted,
            "status": self.status,
            "direction": self.direction,
            "message_type": self.message_type,
            "msg_id": self.msg_id,
            "transaction_id": self.transaction_id,
            "correlation_id": self.correlation_id,
            "canonical": self.canonical.as_dict() if self.canonical is not None else None,
            "validation": self.validation.as_dict(),
        }


@dataclass(frozen=True)
class StoredMessage:
    """A row read from ``iso_messages`` with its parsed validation JSON."""

    id: str
    transaction_id: str | None
    msg_id: str | None
    msg_type: str
    direction: str
    status: str
    payload_xml: str
    validation: Mapping[str, Any]
    created_at: str

    @property
    def correlation_id(self) -> str | None:
        value = self.validation.get("correlation_id")
        return value if isinstance(value, str) else None

    @property
    def valid(self) -> bool:
        return bool(self.validation.get("valid"))

    @property
    def canonical(self) -> Mapping[str, Any] | None:
        value = self.validation.get("canonical")
        return value if isinstance(value, Mapping) else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "transaction_id": self.transaction_id,
            "msg_id": self.msg_id,
            "msg_type": self.msg_type,
            "direction": self.direction,
            "status": self.status,
            "payload_xml": self.payload_xml,
            "validation": dict(self.validation),
            "created_at": self.created_at,
            "correlation_id": self.correlation_id,
        }


@dataclass(frozen=True)
class LifecycleState:
    """Lifecycle view of one stored ISO 20022 message."""

    record_id: str
    status: str
    terminal: bool
    allowed_transitions: tuple[str, ...]
    direction: str
    message_type: str
    msg_id: str | None
    transaction_id: str | None
    correlation_id: str | None
    valid: bool
    issue_codes: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "status": self.status,
            "terminal": self.terminal,
            "allowed_transitions": list(self.allowed_transitions),
            "direction": self.direction,
            "message_type": self.message_type,
            "msg_id": self.msg_id,
            "transaction_id": self.transaction_id,
            "correlation_id": self.correlation_id,
            "valid": self.valid,
            "issue_codes": list(self.issue_codes),
        }


@dataclass(frozen=True)
class _Extraction:
    """Internal per-message extraction result before correlation is attached."""

    transactions: tuple[CanonicalTransaction, ...] = ()
    original_message_id: str | None = None
    original_message_name: str | None = None
    group_status: str | None = None


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ISO20022Error(Exception):
    """Base exception for this module."""


class ISO20022SchemaError(ISO20022Error):
    """The official XSD is missing or could not be compiled."""


class ISO20022ValidationError(ISO20022Error):
    """Raised by :meth:`ISO20022Service.parse` when validation does not pass."""

    def __init__(self, result: ValidationResult, message: str | None = None):
        self.result = result
        self.issues = result.issues
        if message is None:
            message = f"ISO 20022 validation failed with {len(result.errors)} error(s)"
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        return self.result.as_dict()


# ---------------------------------------------------------------------------
# Generic XML helpers and secure parsing
# ---------------------------------------------------------------------------


def _payload_bytes(xml: str | bytes | bytearray) -> bytes:
    if isinstance(xml, str):
        return xml.encode("utf-8")
    if isinstance(xml, (bytes, bytearray)):
        return bytes(xml)
    raise TypeError("xml must be str or bytes")


def _payload_text(xml: str | bytes | bytearray) -> str:
    if isinstance(xml, str):
        return xml
    return bytes(xml).decode("utf-8", errors="replace")


def _secure_parser() -> etree.XMLParser:
    """Return the hardened XML parser used for payloads and schemas.

    Entity resolution and network access are disabled, DTD loading is disabled
    and ``huge_tree`` is off (the default bungled-XML protections stay active).
    DOCTYPE declarations are rejected before parsing and checked again after
    parsing for defence in depth.
    """

    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        huge_tree=False,
        load_dtd=False,
        dtd_validation=False,
        recover=False,
    )


_FORBIDDEN_DTD_MARKERS = (b"<!doctype", b"<!entity")


def _contains_forbidden_dtd(data: bytes) -> bool:
    """Detect DOCTYPE/entity declarations, including UTF-16-style encodings."""

    lowered = data.lower()
    compact = lowered.replace(b"\x00", b"")
    return any(marker in lowered or marker in compact for marker in _FORBIDDEN_DTD_MARKERS)


def _local_name(element: etree._Element) -> str:
    if not isinstance(element.tag, str):
        return ""
    return etree.QName(element).localname


def _first_element(
    scope: etree._Element | None,
    xpath: str,
    namespaces: Mapping[str, str],
) -> etree._Element | None:
    if scope is None:
        return None
    matches = scope.xpath(xpath, namespaces=namespaces)
    if not matches:
        return None
    match = matches[0]
    return match if isinstance(match, etree._Element) else None


def _first_text(
    scope: etree._Element | None,
    xpath: str,
    namespaces: Mapping[str, str],
) -> str | None:
    if scope is None:
        return None
    matches = scope.xpath(xpath, namespaces=namespaces)
    if not matches:
        return None
    match = matches[0]
    if isinstance(match, etree._Element):
        value = match.text or ""
    else:
        value = str(match)
    value = value.strip()
    return value or None


def _unique_strings(*groups: Iterable[str | None] | str | None) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for group in groups:
        if group is None:
            continue
        values: Iterable[str | None] = (group,) if isinstance(group, str) else group
        for value in values:
            if value and value not in seen:
                seen.add(value)
                result.append(value)
    return tuple(result)


def _amount_from(
    scope: etree._Element | None,
    xpath: str,
    namespaces: Mapping[str, str],
) -> tuple[Decimal | None, str | None]:
    """Read an XML amount into an exact Decimal plus its ``Ccy`` attribute."""

    if scope is None:
        return None, None
    matches = scope.xpath(xpath, namespaces=namespaces)
    if not matches:
        return None, None
    element = matches[0]
    if not isinstance(element, etree._Element):
        return None, None
    currency = element.get("Ccy")
    text = (element.text or "").strip()
    if not text:
        return None, currency.strip() if currency else None
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None, currency.strip() if currency else None
    if not amount.is_finite():
        return None, currency.strip() if currency else None
    return amount, currency.strip() if currency else None


def _party_from(
    node: etree._Element | None,
    namespaces: Mapping[str, str],
    *,
    account_node: etree._Element | None = None,
    agent_node: etree._Element | None = None,
) -> Party:
    """Extract a party from PartyIdentification135 or a financial institution."""

    name = None
    country = None
    own_bic = None
    if node is not None:
        name = _first_text(node, "./iso:Nm", namespaces) or _first_text(
            node, "./iso:FinInstnId/iso:Nm", namespaces
        )
        country = _first_text(node, "./iso:CtryOfRes", namespaces)
        own_bic = _first_text(node, "./iso:FinInstnId/iso:BICFI", namespaces)

    account = None
    account_scheme = None
    if account_node is not None:
        account = _first_text(account_node, "./iso:Id/iso:IBAN", namespaces)
        if account:
            account_scheme = "IBAN"
        else:
            account = _first_text(account_node, "./iso:Id/iso:Othr/iso:Id", namespaces)
            if account:
                account_scheme = "OTHR"

    agent_bic = None
    if agent_node is not None:
        agent_bic = _first_text(agent_node, "./iso:FinInstnId/iso:BICFI", namespaces)
    if agent_bic is None:
        agent_bic = own_bic

    return Party(
        name=name,
        account=account,
        account_scheme=account_scheme,
        agent_bic=agent_bic,
        country=country,
    )


def _party_from_original_ref(
    reference: etree._Element | None,
    side: str,
    namespaces: Mapping[str, str],
) -> Party:
    """Extract a Party40Choice (``Dbtr``/``Cdtr``) from an OrgnlTxRef/RltdPties."""

    if reference is None:
        return Party()
    side_node = _first_element(reference, f"./iso:{side}", namespaces)
    account_node = _first_element(reference, f"./iso:{side}Acct", namespaces)
    agent_node = _first_element(reference, f"./iso:{side}Agt", namespaces)
    if side_node is None:
        return _party_from(None, namespaces, account_node=account_node, agent_node=agent_node)
    party_node = _first_element(side_node, "./iso:Pty", namespaces)
    if party_node is not None:
        return _party_from(
            party_node,
            namespaces,
            account_node=account_node,
            agent_node=agent_node,
        )
    agent_choice = _first_element(side_node, "./iso:Agt", namespaces)
    if agent_choice is not None:
        return _party_from(
            agent_choice,
            namespaces,
            account_node=account_node,
            agent_node=agent_node,
        )
    return _party_from(side_node, namespaces, account_node=account_node, agent_node=agent_node)


def _remittance_info(scope: etree._Element, namespaces: Mapping[str, str]) -> tuple[str, ...]:
    """Return unstructured remittance text plus structured creditor reference text."""

    values: list[str] = []
    for xpath in (
        ".//iso:RmtInf/iso:Ustrd",
        ".//iso:RmtInf/iso:Strd/iso:CdtrRefInf/iso:Ref",
        ".//iso:RmtInf/iso:Strd/iso:AddtlRmtInf",
    ):
        for element in scope.xpath(xpath, namespaces=namespaces):
            if isinstance(element, etree._Element):
                text = (element.text or "").strip()
                if text and text not in values:
                    values.append(text)
    return tuple(values)


_IDENTIFIER_LOCAL_NAMES = frozenset(
    {
        "MsgId",
        "PmtInfId",
        "InstrId",
        "EndToEndId",
        "UETR",
        "TxId",
        "ClrSysRef",
        "StsId",
        "StsReqId",
        "RtrId",
        "OrgnlMsgId",
        "OrgnlPmtInfId",
        "OrgnlInstrId",
        "OrgnlEndToEndId",
        "OrgnlTxId",
        "OrgnlUETR",
        "OrgnlClrSysRef",
        "AcctSvcrRef",
        "NtryRef",
        "AcctOwnrTxId",
        "AcctSvcrTxId",
        "MktInfrstrctrTxId",
        "PrcgId",
    }
)


def _collect_references(scope: etree._Element) -> tuple[str, ...]:
    seen: set[str] = set()
    references: list[str] = []
    for element in scope.iter():
        if not isinstance(element.tag, str):
            continue
        if etree.QName(element).localname not in _IDENTIFIER_LOCAL_NAMES:
            continue
        value = (element.text or "").strip()
        if value and value not in seen:
            seen.add(value)
            references.append(value)
    return tuple(references)


def _collect_accounts(scope: etree._Element, namespaces: Mapping[str, str]) -> tuple[str, ...]:
    seen: set[str] = set()
    accounts: list[str] = []
    for element in scope.iter():
        if not isinstance(element.tag, str):
            continue
        if not etree.QName(element).localname.endswith("Acct"):
            continue
        candidates = [
            _first_text(element, "./iso:Id/iso:IBAN", namespaces),
            _first_text(element, "./iso:Id/iso:Othr/iso:Id", namespaces),
        ]
        for candidate in candidates:
            if candidate and candidate not in seen:
                seen.add(candidate)
                accounts.append(candidate)
    return tuple(accounts)


def _payload_anchor(payload_sha256: str) -> str:
    return f"payload:{payload_sha256}"


def _correlation_id(anchor: str) -> str:
    return "CORR-" + sha256_hex(f"agora:iso20022:{anchor}")[2:26].upper()


def _correlation_anchor(canonical: CanonicalPayment, payload_sha256: str) -> str:
    for candidate in (
        canonical.end_to_end_id,
        canonical.uetr,
        canonical.transaction_id,
        canonical.original_message_id,
        canonical.message_id,
    ):
        if candidate:
            return candidate
    return _payload_anchor(payload_sha256)


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def _original_tx_ref_details(
    reference: etree._Element | None,
    namespaces: Mapping[str, str],
) -> tuple[Decimal | None, str | None, str | None, Party, Party, tuple[str, ...]]:
    """Extract amount/date/parties/remittance from an OriginalTransactionReference28."""

    if reference is None:
        return None, None, None, Party(), Party(), ()
    amount, currency = _amount_from(reference, "./iso:IntrBkSttlmAmt", namespaces)
    if amount is None:
        amount, currency = _amount_from(reference, "./iso:Amt/iso:InstdAmt", namespaces)
    settlement_date = (
        _first_text(reference, "./iso:IntrBkSttlmDt", namespaces)
        or _first_text(reference, "./iso:ReqdExctnDt/iso:Dt", namespaces)
        or _first_text(reference, "./iso:ReqdColltnDt", namespaces)
    )
    debtor = _party_from_original_ref(reference, "Dbtr", namespaces)
    creditor = _party_from_original_ref(reference, "Cdtr", namespaces)
    remittance_info = _remittance_info(reference, namespaces)
    return amount, currency, settlement_date, debtor, creditor, remittance_info


def _extract_pain001(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    transactions: list[CanonicalTransaction] = []
    for payment_info in root.xpath("./*/iso:PmtInf", namespaces=ns):
        debtor = _party_from(
            _first_element(payment_info, "./iso:Dbtr", ns),
            ns,
            account_node=_first_element(payment_info, "./iso:DbtrAcct", ns),
            agent_node=_first_element(payment_info, "./iso:DbtrAgt", ns),
        )
        settlement_date = _first_text(payment_info, "./iso:ReqdExctnDt/iso:Dt", ns) or _first_text(
            payment_info, "./iso:ReqdExctnDt/iso:DtTm", ns
        )
        for transaction in payment_info.xpath("./iso:CdtTrfTxInf", namespaces=ns):
            end_to_end_id = _first_text(transaction, "./iso:PmtId/iso:EndToEndId", ns)
            amount, currency = _amount_from(transaction, "./iso:Amt/iso:InstdAmt", ns)
            if amount is None:
                amount, currency = _amount_from(transaction, "./iso:Amt/iso:EqvtAmt/iso:Amt", ns)
            creditor = _party_from(
                _first_element(transaction, "./iso:Cdtr", ns),
                ns,
                account_node=_first_element(transaction, "./iso:CdtrAcct", ns),
                agent_node=_first_element(transaction, "./iso:CdtrAgt", ns),
            )
            transactions.append(
                CanonicalTransaction(
                    transaction_id=end_to_end_id,
                    end_to_end_id=end_to_end_id,
                    instr_id=_first_text(transaction, "./iso:PmtId/iso:InstrId", ns),
                    uetr=_first_text(transaction, "./iso:PmtId/iso:UETR", ns),
                    amount=amount,
                    currency=currency,
                    settlement_date=settlement_date,
                    debtor=debtor,
                    creditor=creditor,
                    remittance_info=_remittance_info(transaction, ns),
                    references=_collect_references(transaction),
                    accounts=_unique_strings(
                        (debtor.account, creditor.account),
                        _collect_accounts(transaction, ns),
                    ),
                )
            )
    return _Extraction(transactions=tuple(transactions))


def _extract_pacs008(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    transactions: list[CanonicalTransaction] = []
    header_settlement_date = _first_text(root, "./*/iso:GrpHdr/iso:IntrBkSttlmDt", ns)
    for transaction in root.xpath("./*/iso:CdtTrfTxInf", namespaces=ns):
        end_to_end_id = _first_text(transaction, "./iso:PmtId/iso:EndToEndId", ns)
        amount, currency = _amount_from(transaction, "./iso:IntrBkSttlmAmt", ns)
        debtor = _party_from(
            _first_element(transaction, "./iso:Dbtr", ns),
            ns,
            account_node=_first_element(transaction, "./iso:DbtrAcct", ns),
            agent_node=_first_element(transaction, "./iso:DbtrAgt", ns),
        )
        creditor = _party_from(
            _first_element(transaction, "./iso:Cdtr", ns),
            ns,
            account_node=_first_element(transaction, "./iso:CdtrAcct", ns),
            agent_node=_first_element(transaction, "./iso:CdtrAgt", ns),
        )
        transactions.append(
            CanonicalTransaction(
                transaction_id=_first_text(transaction, "./iso:PmtId/iso:TxId", ns) or end_to_end_id,
                end_to_end_id=end_to_end_id,
                instr_id=_first_text(transaction, "./iso:PmtId/iso:InstrId", ns),
                uetr=_first_text(transaction, "./iso:PmtId/iso:UETR", ns),
                amount=amount,
                currency=currency,
                settlement_date=_first_text(transaction, "./iso:IntrBkSttlmDt", ns) or header_settlement_date,
                debtor=debtor,
                creditor=creditor,
                remittance_info=_remittance_info(transaction, ns),
                references=_collect_references(transaction),
                accounts=_unique_strings(
                    (debtor.account, creditor.account),
                    _collect_accounts(transaction, ns),
                ),
            )
        )
    return _Extraction(transactions=tuple(transactions))


def _extract_pacs009(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    transactions: list[CanonicalTransaction] = []
    header_settlement_date = _first_text(root, "./*/iso:GrpHdr/iso:IntrBkSttlmDt", ns)
    for transaction in root.xpath("./*/iso:CdtTrfTxInf", namespaces=ns):
        end_to_end_id = _first_text(transaction, "./iso:PmtId/iso:EndToEndId", ns)
        amount, currency = _amount_from(transaction, "./iso:IntrBkSttlmAmt", ns)
        debtor = _party_from(
            _first_element(transaction, "./iso:Dbtr", ns),
            ns,
            account_node=_first_element(transaction, "./iso:DbtrAcct", ns),
            agent_node=_first_element(transaction, "./iso:DbtrAgt", ns),
        )
        creditor = _party_from(
            _first_element(transaction, "./iso:Cdtr", ns),
            ns,
            account_node=_first_element(transaction, "./iso:CdtrAcct", ns),
            agent_node=_first_element(transaction, "./iso:CdtrAgt", ns),
        )
        transactions.append(
            CanonicalTransaction(
                transaction_id=_first_text(transaction, "./iso:PmtId/iso:TxId", ns) or end_to_end_id,
                end_to_end_id=end_to_end_id,
                instr_id=_first_text(transaction, "./iso:PmtId/iso:InstrId", ns),
                uetr=_first_text(transaction, "./iso:PmtId/iso:UETR", ns),
                amount=amount,
                currency=currency,
                settlement_date=_first_text(transaction, "./iso:IntrBkSttlmDt", ns) or header_settlement_date,
                debtor=debtor,
                creditor=creditor,
                remittance_info=_remittance_info(transaction, ns),
                references=_collect_references(transaction),
                accounts=_unique_strings(
                    (debtor.account, creditor.account),
                    _collect_accounts(transaction, ns),
                ),
            )
        )
    return _Extraction(transactions=tuple(transactions))


def _extract_pain002(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    original_group = _first_element(root, "./*/iso:OrgnlGrpInfAndSts", ns)
    original_message_id = _first_text(original_group, "./iso:OrgnlMsgId", ns)
    original_message_name = _first_text(original_group, "./iso:OrgnlMsgNmId", ns)
    group_status = _first_text(original_group, "./iso:GrpSts", ns)
    transactions: list[CanonicalTransaction] = []
    for payment_info in root.xpath("./*/iso:OrgnlPmtInfAndSts", namespaces=ns):
        payment_info_status = _first_text(payment_info, "./iso:PmtInfSts", ns)
        for transaction in payment_info.xpath("./iso:TxInfAndSts", namespaces=ns):
            end_to_end_id = _first_text(transaction, "./iso:OrgnlEndToEndId", ns)
            reference = _first_element(transaction, "./iso:OrgnlTxRef", ns)
            (
                amount,
                currency,
                settlement_date,
                debtor,
                creditor,
                remittance_info,
            ) = _original_tx_ref_details(reference, ns)
            transactions.append(
                CanonicalTransaction(
                    transaction_id=end_to_end_id,
                    end_to_end_id=end_to_end_id,
                    instr_id=_first_text(transaction, "./iso:OrgnlInstrId", ns),
                    uetr=_first_text(transaction, "./iso:OrgnlUETR", ns),
                    amount=amount,
                    currency=currency,
                    settlement_date=settlement_date,
                    debtor=debtor,
                    creditor=creditor,
                    remittance_info=remittance_info,
                    references=_collect_references(transaction),
                    accounts=_unique_strings(
                        (debtor.account, creditor.account),
                        _collect_accounts(transaction, ns),
                    ),
                    status=_first_text(transaction, "./iso:TxSts", ns) or payment_info_status,
                )
            )
    return _Extraction(
        transactions=tuple(transactions),
        original_message_id=original_message_id,
        original_message_name=original_message_name,
        group_status=group_status,
    )


def _extract_pacs002(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    original_group = _first_element(root, "./*/iso:OrgnlGrpInfAndSts", ns)
    original_message_id = _first_text(original_group, "./iso:OrgnlMsgId", ns)
    original_message_name = _first_text(original_group, "./iso:OrgnlMsgNmId", ns)
    group_status = _first_text(original_group, "./iso:GrpSts", ns)
    transactions: list[CanonicalTransaction] = []
    for transaction in root.xpath("./*/iso:TxInfAndSts", namespaces=ns):
        end_to_end_id = _first_text(transaction, "./iso:OrgnlEndToEndId", ns)
        reference = _first_element(transaction, "./iso:OrgnlTxRef", ns)
        amount, currency, settlement_date, debtor, creditor, remittance_info = _original_tx_ref_details(
            reference, ns
        )
        transactions.append(
            CanonicalTransaction(
                transaction_id=_first_text(transaction, "./iso:OrgnlTxId", ns) or end_to_end_id,
                end_to_end_id=end_to_end_id,
                instr_id=_first_text(transaction, "./iso:OrgnlInstrId", ns),
                uetr=_first_text(transaction, "./iso:OrgnlUETR", ns),
                amount=amount,
                currency=currency,
                settlement_date=settlement_date,
                debtor=debtor,
                creditor=creditor,
                remittance_info=remittance_info,
                references=_collect_references(transaction),
                accounts=_unique_strings(
                    (debtor.account, creditor.account),
                    _collect_accounts(transaction, ns),
                ),
                status=_first_text(transaction, "./iso:TxSts", ns),
            )
        )
    if original_message_id is None:
        original_message_id = _first_text(root, "./*/iso:TxInfAndSts/iso:OrgnlGrpInf/iso:OrgnlMsgId", ns)
    if original_message_name is None:
        original_message_name = _first_text(root, "./*/iso:TxInfAndSts/iso:OrgnlGrpInf/iso:OrgnlMsgNmId", ns)
    return _Extraction(
        transactions=tuple(transactions),
        original_message_id=original_message_id,
        original_message_name=original_message_name,
        group_status=group_status,
    )


def _extract_pacs004(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    original_group = _first_element(root, "./*/iso:OrgnlGrpInf", ns)
    original_message_id = _first_text(original_group, "./iso:OrgnlMsgId", ns)
    original_message_name = _first_text(original_group, "./iso:OrgnlMsgNmId", ns)
    header_settlement_date = _first_text(root, "./*/iso:GrpHdr/iso:IntrBkSttlmDt", ns)
    transactions: list[CanonicalTransaction] = []
    for transaction in root.xpath("./*/iso:TxInf", namespaces=ns):
        reference = _first_element(transaction, "./iso:OrgnlTxRef", ns)
        (
            reference_amount,
            reference_currency,
            reference_settlement_date,
            reference_debtor,
            reference_creditor,
            reference_remittance,
        ) = _original_tx_ref_details(reference, ns)
        amount, currency = _amount_from(transaction, "./iso:RtrdIntrBkSttlmAmt", ns)
        if amount is None:
            amount, currency = reference_amount, reference_currency
        end_to_end_id = _first_text(transaction, "./iso:OrgnlEndToEndId", ns)
        transactions.append(
            CanonicalTransaction(
                transaction_id=_first_text(transaction, "./iso:OrgnlTxId", ns)
                or end_to_end_id
                or _first_text(transaction, "./iso:RtrId", ns),
                end_to_end_id=end_to_end_id,
                instr_id=_first_text(transaction, "./iso:OrgnlInstrId", ns),
                uetr=_first_text(transaction, "./iso:OrgnlUETR", ns),
                amount=amount,
                currency=currency,
                settlement_date=_first_text(transaction, "./iso:IntrBkSttlmDt", ns)
                or _first_text(transaction, "./iso:OrgnlIntrBkSttlmDt", ns)
                or reference_settlement_date
                or header_settlement_date,
                debtor=reference_debtor,
                creditor=reference_creditor,
                remittance_info=reference_remittance,
                references=_collect_references(transaction),
                accounts=_unique_strings(
                    (reference_debtor.account, reference_creditor.account),
                    _collect_accounts(transaction, ns),
                ),
            )
        )
    if original_message_id is None:
        original_message_id = _first_text(root, "./*/iso:TxInf/iso:OrgnlGrpInf/iso:OrgnlMsgId", ns)
    if original_message_name is None:
        original_message_name = _first_text(root, "./*/iso:TxInf/iso:OrgnlGrpInf/iso:OrgnlMsgNmId", ns)
    return _Extraction(
        transactions=tuple(transactions),
        original_message_id=original_message_id,
        original_message_name=original_message_name,
    )


def _extract_pacs028(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    original_group = _first_element(root, "./*/iso:OrgnlGrpInf", ns)
    original_message_id = _first_text(original_group, "./iso:OrgnlMsgId", ns)
    original_message_name = _first_text(original_group, "./iso:OrgnlMsgNmId", ns)
    transactions: list[CanonicalTransaction] = []
    for transaction in root.xpath("./*/iso:TxInf", namespaces=ns):
        end_to_end_id = _first_text(transaction, "./iso:OrgnlEndToEndId", ns)
        reference = _first_element(transaction, "./iso:OrgnlTxRef", ns)
        amount, currency, settlement_date, debtor, creditor, remittance_info = _original_tx_ref_details(
            reference, ns
        )
        transactions.append(
            CanonicalTransaction(
                transaction_id=_first_text(transaction, "./iso:OrgnlTxId", ns) or end_to_end_id,
                end_to_end_id=end_to_end_id,
                instr_id=_first_text(transaction, "./iso:OrgnlInstrId", ns),
                uetr=_first_text(transaction, "./iso:OrgnlUETR", ns),
                amount=amount,
                currency=currency,
                settlement_date=settlement_date,
                debtor=debtor,
                creditor=creditor,
                remittance_info=remittance_info,
                references=_collect_references(transaction),
                accounts=_unique_strings(
                    (debtor.account, creditor.account),
                    _collect_accounts(transaction, ns),
                ),
            )
        )
    if original_message_id is None:
        original_message_id = _first_text(root, "./*/iso:TxInf/iso:OrgnlGrpInf/iso:OrgnlMsgId", ns)
    if original_message_name is None:
        original_message_name = _first_text(root, "./*/iso:TxInf/iso:OrgnlGrpInf/iso:OrgnlMsgNmId", ns)
    return _Extraction(
        transactions=tuple(transactions),
        original_message_id=original_message_id,
        original_message_name=original_message_name,
    )


def _extract_camt053(root: etree._Element, ns: Mapping[str, str]) -> _Extraction:
    transactions: list[CanonicalTransaction] = []
    for statement in root.xpath("./*/iso:Stmt", namespaces=ns):
        statement_accounts = _collect_accounts(statement, ns)
        for entry in statement.xpath("./iso:Ntry", namespaces=ns):
            transaction_details = _first_element(entry, ".//iso:TxDtls", ns)
            related_parties = _first_element(transaction_details, "./iso:RltdPties", ns)
            debtor = _party_from_original_ref(related_parties, "Dbtr", ns)
            creditor = _party_from_original_ref(related_parties, "Cdtr", ns)
            end_to_end_id = _first_text(entry, ".//iso:TxDtls/iso:Refs/iso:EndToEndId", ns)
            transaction_id = (
                _first_text(entry, ".//iso:TxDtls/iso:Refs/iso:TxId", ns)
                or end_to_end_id
                or _first_text(entry, "./iso:AcctSvcrRef", ns)
                or _first_text(entry, "./iso:NtryRef", ns)
            )
            amount, currency = _amount_from(entry, "./iso:Amt", ns)
            transactions.append(
                CanonicalTransaction(
                    transaction_id=transaction_id,
                    end_to_end_id=end_to_end_id,
                    instr_id=_first_text(entry, ".//iso:TxDtls/iso:Refs/iso:InstrId", ns),
                    uetr=_first_text(entry, ".//iso:TxDtls/iso:Refs/iso:UETR", ns),
                    amount=amount,
                    currency=currency,
                    settlement_date=_first_text(entry, "./iso:ValDt/iso:Dt", ns)
                    or _first_text(entry, "./iso:ValDt/iso:DtTm", ns),
                    debtor=debtor,
                    creditor=creditor,
                    remittance_info=_remittance_info(entry, ns),
                    references=_collect_references(entry),
                    accounts=_unique_strings(
                        statement_accounts,
                        (debtor.account, creditor.account),
                        _collect_accounts(entry, ns),
                    ),
                    status=_first_text(entry, "./iso:Sts/iso:Cd", ns)
                    or _first_text(entry, "./iso:Sts/iso:Prtry", ns),
                )
            )
    return _Extraction(transactions=tuple(transactions))


_EXTRACTORS: Mapping[str, Callable[[etree._Element, Mapping[str, str]], _Extraction]] = {
    PAIN_001_001_09: _extract_pain001,
    PAIN_002_001_10: _extract_pain002,
    PACS_008_001_08: _extract_pacs008,
    PACS_009_001_08: _extract_pacs009,
    PACS_002_001_10: _extract_pacs002,
    PACS_004_001_09: _extract_pacs004,
    PACS_028_001_03: _extract_pacs028,
    CAMT_053_001_08: _extract_camt053,
}


def _build_canonical(
    message_type: str,
    root: etree._Element,
    namespaces: Mapping[str, str],
    extraction: _Extraction,
    payload_sha256: str,
) -> CanonicalPayment:
    first = extraction.transactions[0] if extraction.transactions else None
    canonical = CanonicalPayment(
        message_type=message_type,
        message_id=_first_text(root, "./*/iso:GrpHdr/iso:MsgId", namespaces),
        creation_timestamp=_first_text(root, "./*/iso:GrpHdr/iso:CreDtTm", namespaces),
        family=message_type.split(".", 1)[0],
        transaction_id=first.transaction_id if first else None,
        end_to_end_id=first.end_to_end_id if first else None,
        instr_id=first.instr_id if first else None,
        uetr=first.uetr if first else None,
        amount=first.amount if first else None,
        currency=first.currency if first else None,
        debtor=first.debtor if first else Party(),
        creditor=first.creditor if first else Party(),
        settlement_date=first.settlement_date if first else None,
        remittance_info=first.remittance_info if first else (),
        references=_collect_references(root),
        accounts=_collect_accounts(root, namespaces),
        original_message_id=extraction.original_message_id,
        original_message_name=extraction.original_message_name,
        status=(first.status if first and first.status else extraction.group_status),
        transaction_count=len(extraction.transactions),
        transactions=extraction.transactions,
    )
    anchor = _correlation_anchor(canonical, payload_sha256)
    return replace(
        canonical,
        correlation_anchor=anchor,
        correlation_id=_correlation_id(anchor),
    )


def _extract_canonical(
    message_type: str,
    root: etree._Element,
    payload_sha256: str,
) -> CanonicalPayment:
    namespaces = {"iso": MESSAGE_NAMESPACES[message_type]}
    extraction = _EXTRACTORS[message_type](root, namespaces)
    return _build_canonical(message_type, root, namespaces, extraction, payload_sha256)


# ---------------------------------------------------------------------------
# Business validation
# ---------------------------------------------------------------------------

BusinessValidator = Callable[[str, CanonicalPayment], Iterable[Any]]


def _decimal_scale(value: Decimal) -> int:
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN/Infinity are rejected at extraction
        return 0
    return max(0, -exponent)


def synthetic_business_validator(
    message_type: str,
    canonical: CanonicalPayment,
) -> list[ValidationIssue]:
    """Default SYNTHETIC business checks for Project Agora.

    These checks are deliberately simpler than any real payment-scheme rulebook:
    required amount/currency for payment messages, amount > 0, at most two
    fractional digits, a parseable timezone-aware ISO creation timestamp and a
    cross-message correlation reference where a message type requires one.
    They are **not** official scheme or market-practice validation.
    """

    issues: list[ValidationIssue] = []
    amount_required = message_type in AMOUNT_REQUIRED_MESSAGE_TYPES

    if amount_required and canonical.amount is None:
        issues.append(
            ValidationIssue(
                code="BUSINESS_AMOUNT_REQUIRED",
                message=f"{message_type} requires an amount",
                path="/canonical/amount",
                source=SOURCE_BUSINESS,
            )
        )
    if canonical.currency is None and (amount_required or canonical.amount is not None):
        issues.append(
            ValidationIssue(
                code="BUSINESS_CURRENCY_REQUIRED",
                message=f"{message_type} requires a currency",
                path="/canonical/currency",
                source=SOURCE_BUSINESS,
            )
        )
    if canonical.currency is not None and not re.fullmatch(r"[A-Z]{3}", canonical.currency):
        issues.append(
            ValidationIssue(
                code="BUSINESS_CURRENCY_INVALID",
                message=f"currency {canonical.currency!r} is not a three-letter uppercase code",
                path="/canonical/currency",
                source=SOURCE_BUSINESS,
            )
        )
    if canonical.amount is not None:
        if canonical.amount <= 0:
            issues.append(
                ValidationIssue(
                    code="BUSINESS_AMOUNT_NOT_POSITIVE",
                    message=f"amount {canonical.amount} must be greater than zero",
                    path="/canonical/amount",
                    source=SOURCE_BUSINESS,
                )
            )
        if _decimal_scale(canonical.amount) > 2:
            issues.append(
                ValidationIssue(
                    code="BUSINESS_CURRENCY_SCALE",
                    message=(
                        f"amount {canonical.amount} has more than two fractional digits "
                        "(synthetic currency scale check)"
                    ),
                    path="/canonical/amount",
                    source=SOURCE_BUSINESS,
                )
            )

    if canonical.creation_timestamp is None:
        issues.append(
            ValidationIssue(
                code="BUSINESS_TIMESTAMP_REQUIRED",
                message="message creation timestamp is required",
                path="/canonical/creation_timestamp",
                source=SOURCE_BUSINESS,
            )
        )
    else:
        try:
            parse_utc(canonical.creation_timestamp)
        except ValueError:
            issues.append(
                ValidationIssue(
                    code="BUSINESS_TIMESTAMP_INVALID",
                    message=(
                        f"creation timestamp {canonical.creation_timestamp!r} is not a "
                        "timezone-aware ISO 8601 timestamp"
                    ),
                    path="/canonical/creation_timestamp",
                    source=SOURCE_BUSINESS,
                )
            )

    if message_type in TRANSACTION_CORRELATION_MESSAGE_TYPES:
        has_correlation = bool(canonical.end_to_end_id or canonical.transaction_id)
    elif message_type in REFERENCE_CORRELATION_MESSAGE_TYPES:
        has_correlation = bool(
            canonical.original_message_id or canonical.end_to_end_id or canonical.transaction_id
        )
    elif message_type in ACCOUNT_OR_REFERENCE_CORRELATION_MESSAGE_TYPES:
        has_correlation = bool(
            canonical.accounts
            or canonical.original_message_id
            or canonical.end_to_end_id
            or canonical.transaction_id
        )
    else:
        has_correlation = True
    if not has_correlation:
        issues.append(
            ValidationIssue(
                code="BUSINESS_CORRELATION_REFERENCE_REQUIRED",
                message=(
                    f"{message_type} does not carry a required transaction, end-to-end, "
                    "original-message or account reference"
                ),
                path="/canonical/correlation_id",
                source=SOURCE_BUSINESS,
            )
        )

    return issues


def _coerce_business_issues(raw: Any) -> list[ValidationIssue]:
    """Normalize validator hook output into ValidationIssue objects."""

    if raw is None:
        return []
    if isinstance(raw, (ValidationIssue, Mapping, str, bytes)):
        items: list[Any] = [raw]
    else:
        try:
            items = list(raw)
        except TypeError:
            items = [raw]

    issues: list[ValidationIssue] = []
    for item in items:
        if isinstance(item, ValidationIssue):
            issues.append(item)
        elif isinstance(item, Mapping):
            details = item.get("details")
            issues.append(
                ValidationIssue(
                    code=str(item.get("code") or "BUSINESS_RULE_FAILED"),
                    message=str(item.get("message") or item),
                    path=item.get("path"),
                    source=str(item.get("source") or SOURCE_BUSINESS),
                    severity=str(item.get("severity") or "ERROR"),
                    line=item.get("line"),
                    column=item.get("column"),
                    details=dict(details) if isinstance(details, Mapping) else {},
                )
            )
        else:
            issues.append(
                ValidationIssue(
                    code="BUSINESS_RULE_FAILED",
                    message=str(item),
                    source=SOURCE_BUSINESS,
                )
            )
    return issues


def _business_validator_metadata(validator: BusinessValidator) -> tuple[str, bool, str | None]:
    if validator is synthetic_business_validator:
        return (
            SYNTHETIC_BUSINESS_RULES_PROFILE,
            True,
            SYNTHETIC_BUSINESS_RULES_DISCLAIMER,
        )
    name = getattr(validator, "__name__", type(validator).__name__)
    return f"CUSTOM:{name}", False, None


# ---------------------------------------------------------------------------
# XSD validation helpers
# ---------------------------------------------------------------------------


def _xsd_issue_code(error_type: str | None, message: str | None) -> str:
    message = message or ""
    if "Missing child element" in message:
        return "XSD_MISSING_ELEMENT"
    mapping = {
        "SCHEMAV_CVC_FRACTIONDIGITS_VALID": "XSD_FRACTION_DIGITS",
        "SCHEMAV_CVC_TOTALDIGITS_VALID": "XSD_TOTAL_DIGITS",
        "SCHEMAV_CVC_DATATYPE_VALID_1_2_1": "XSD_DATATYPE",
        "SCHEMAV_CVC_PATTERN_VALID": "XSD_PATTERN",
        "SCHEMAV_CVC_ENUMERATION_VALID": "XSD_ENUMERATION",
        "SCHEMAV_CVC_MINLENGTH_VALID": "XSD_LENGTH",
        "SCHEMAV_CVC_MAXLENGTH_VALID": "XSD_LENGTH",
        "SCHEMAV_CVC_MININCLUSIVE_VALID": "XSD_RANGE",
        "SCHEMAV_CVC_MAXINCLUSIVE_VALID": "XSD_RANGE",
        "SCHEMAV_CVC_ATTRIBUTE_VALID": "XSD_ATTRIBUTE",
        "SCHEMAV_ATTRINVALID": "XSD_ATTRIBUTE",
        "SCHEMAV_ELEMENT_CONTENT": "XSD_UNEXPECTED_ELEMENT",
        "SCHEMAV_MISSING": "XSD_MISSING_ELEMENT",
        "SCHEMAV_UNDECLAREDELEM": "XSD_UNEXPECTED_ELEMENT",
        "SCHEMAV_NOTTOPLEVEL": "XSD_STRUCTURE",
        "SCHEMAV_NOTNILLABLE": "XSD_STRUCTURE",
        "SCHEMAV_NOSCHEMA": "XSD_SCHEMA_UNAVAILABLE",
    }
    return mapping.get(error_type or "", "XSD_SCHEMA_VIOLATION")


def _xsd_issue_from_log_entry(entry: Any) -> ValidationIssue:
    return ValidationIssue(
        code=_xsd_issue_code(entry.type_name, entry.message),
        message=entry.message,
        path=entry.path,
        source=SOURCE_XSD,
        line=entry.line,
        column=entry.column,
        details={
            "xsd_error_type": entry.type_name,
            "xsd_domain": entry.domain_name,
        },
    )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ISO20022Service:
    """Validate, parse and persist pinned ISO 20022 messages.

    Parameters
    ----------
    store:
        Optional :class:`agora.store.Store`.  When supplied, :meth:`ingest`
        writes the ``iso_messages`` row and the retrieval/lifecycle methods use
        it.  Validation and parsing work without a store.
    schema_dir:
        Directory containing the eight official XSD files.  Defaults to
        ``schemas/iso20022`` in the repository.
    business_validator:
        Optional pluggable validator called as
        ``validator(message_type, canonical) -> list[errors]``.  It replaces the
        synthetic default when supplied.  ``validator`` is accepted as an alias.
    """

    def __init__(
        self,
        store: Store | None = None,
        schema_dir: str | Path | None = None,
        *,
        business_validator: BusinessValidator | None = None,
        validator: BusinessValidator | None = None,
    ) -> None:
        if business_validator is not None and validator is not None:
            raise TypeError("pass either business_validator or validator, not both")
        selected = validator if validator is not None else business_validator
        self.store = store
        self.schema_dir = Path(schema_dir) if schema_dir is not None else DEFAULT_SCHEMA_DIR
        self.business_validator: BusinessValidator = (
            selected if selected is not None else synthetic_business_validator
        )
        self._schemas: dict[str, etree.XMLSchema] = {}
        self._lock = threading.RLock()

    # -- schemas -------------------------------------------------------------

    def schema_path(self, message_type: str) -> Path:
        """Return the local XSD path for a pinned message type."""

        if message_type not in SUPPORTED_MESSAGE_TYPES:
            raise ISO20022SchemaError(f"unsupported ISO 20022 message type: {message_type}")
        return self.schema_dir / f"{message_type}.xsd"

    def _get_schema(self, message_type: str) -> etree.XMLSchema:
        with self._lock:
            cached = self._schemas.get(message_type)
            if cached is not None:
                return cached
            path = self.schema_path(message_type)
            if not path.is_file():
                raise ISO20022SchemaError(f"official ISO 20022 XSD not found: {path}")
            try:
                schema_document = etree.parse(str(path), _secure_parser())
            except (OSError, etree.XMLSyntaxError) as exc:
                raise ISO20022SchemaError(f"cannot read ISO 20022 XSD {path}: {exc}") from exc
            target_namespace = schema_document.getroot().get("targetNamespace")
            if target_namespace != MESSAGE_NAMESPACES[message_type]:
                raise ISO20022SchemaError(
                    f"XSD {path} has targetNamespace {target_namespace!r}, "
                    f"expected {MESSAGE_NAMESPACES[message_type]!r}"
                )
            try:
                schema = etree.XMLSchema(schema_document)
            except etree.XMLSchemaParseError as exc:
                raise ISO20022SchemaError(f"cannot compile ISO 20022 XSD {path}: {exc}") from exc
            self._schemas[message_type] = schema
            return schema

    # -- internal result builders -------------------------------------------

    def _build_result(
        self,
        *,
        message_type: str | None,
        expected_message_type: str | None,
        security_ok: bool,
        xml_ok: bool,
        routing_ok: bool,
        xsd_checked: bool,
        xsd_ok: bool,
        business_checked: bool,
        business_ok: bool,
        issues: list[ValidationIssue] | tuple[ValidationIssue, ...],
        canonical: CanonicalPayment | None,
        payload_sha256: str,
        business_rule_profile: str,
        business_rules_synthetic: bool,
        business_rules_disclaimer: str | None,
    ) -> ValidationResult:
        if canonical is not None:
            correlation_anchor = canonical.correlation_anchor
            correlation_id = canonical.correlation_id
        else:
            correlation_anchor = _payload_anchor(payload_sha256)
            correlation_id = _correlation_id(correlation_anchor)
        return ValidationResult(
            message_type=message_type,
            expected_message_type=expected_message_type,
            security_ok=security_ok,
            xml_ok=xml_ok,
            routing_ok=routing_ok,
            xsd_checked=xsd_checked,
            xsd_ok=xsd_ok,
            business_checked=business_checked,
            business_ok=business_ok,
            issues=tuple(issues),
            canonical=canonical,
            payload_sha256=payload_sha256,
            correlation_anchor=correlation_anchor,
            correlation_id=correlation_id,
            business_rule_profile=business_rule_profile,
            business_rules_synthetic=business_rules_synthetic,
            business_rules_disclaimer=business_rules_disclaimer,
        )

    def _validate_xsd(
        self,
        message_type: str,
        tree: etree._ElementTree,
    ) -> tuple[bool, list[ValidationIssue]]:
        try:
            schema = self._get_schema(message_type)
        except ISO20022SchemaError as exc:
            return False, [
                ValidationIssue(
                    code="XSD_SCHEMA_UNAVAILABLE",
                    message=str(exc),
                    path=None,
                    source=SOURCE_PROCESSING,
                    details={"message_type": message_type},
                )
            ]
        with self._lock:
            try:
                valid = schema.validate(tree)
                errors = list(schema.error_log) if not valid else []
            except etree.XMLSchemaValidateError as exc:
                return False, [
                    ValidationIssue(
                        code="XSD_VALIDATION_ERROR",
                        message=str(exc),
                        path=None,
                        source=SOURCE_PROCESSING,
                        details={"message_type": message_type},
                    )
                ]
        if valid:
            return True, []
        return False, [_xsd_issue_from_log_entry(entry) for entry in errors]

    # -- public validation/parsing -----------------------------------------

    def validate(
        self,
        xml: str | bytes | bytearray,
        expected_type: str | None = None,
        *,
        business_validator: BusinessValidator | None = None,
    ) -> ValidationResult:
        """Run security, XML, XSD, extraction and business validation.

        The XSD stage is official-schema validation of the pinned message
        version.  The business stage is the SYNTHETIC default unless a validator
        was supplied to the constructor or to this call.
        """

        if expected_type is not None and expected_type not in SUPPORTED_MESSAGE_TYPES:
            raise ValueError(f"unsupported expected ISO 20022 message type: {expected_type}")

        selected_validator = business_validator if business_validator is not None else self.business_validator
        profile, synthetic, disclaimer = _business_validator_metadata(selected_validator)

        payload_bytes = _payload_bytes(xml)
        payload_sha256 = sha256_hex(payload_bytes)
        issues: list[ValidationIssue] = []
        security_ok = True
        xml_ok = False
        routing_ok = True

        def result(
            *,
            message_type: str | None,
            xsd_checked: bool = False,
            xsd_ok: bool = False,
            business_checked: bool = False,
            business_ok: bool = False,
            canonical: CanonicalPayment | None = None,
        ) -> ValidationResult:
            return self._build_result(
                message_type=message_type,
                expected_message_type=expected_type,
                security_ok=security_ok,
                xml_ok=xml_ok,
                routing_ok=routing_ok,
                xsd_checked=xsd_checked,
                xsd_ok=xsd_ok,
                business_checked=business_checked,
                business_ok=business_ok,
                issues=issues,
                canonical=canonical,
                payload_sha256=payload_sha256,
                business_rule_profile=profile,
                business_rules_synthetic=synthetic,
                business_rules_disclaimer=disclaimer,
            )

        # Defence in depth: reject DTD/entity declarations before lxml sees them.
        if _contains_forbidden_dtd(payload_bytes):
            security_ok = False
            issues.append(
                ValidationIssue(
                    code="XML_DOCTYPE_FORBIDDEN",
                    message=(
                        "XML DOCTYPE/DTD and entity declarations are forbidden by the Agora ISO 20022 gateway"
                    ),
                    path="/",
                    source=SOURCE_SECURITY,
                    details={"payload_sha256": payload_sha256},
                )
            )
            return result(message_type=None)

        parser = _secure_parser()
        try:
            tree = etree.parse(BytesIO(payload_bytes), parser)
        except (etree.XMLSyntaxError, ValueError) as exc:
            issues.append(
                ValidationIssue(
                    code="XML_MALFORMED",
                    message=str(exc),
                    path="/",
                    source=SOURCE_XML,
                    details={"exception_type": type(exc).__name__},
                )
            )
            return result(message_type=None)

        xml_ok = True
        if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
            security_ok = False
            issues.append(
                ValidationIssue(
                    code="XML_DOCTYPE_FORBIDDEN",
                    message=("XML DOCTYPE/DTD declarations are forbidden by the Agora ISO 20022 gateway"),
                    path="/",
                    source=SOURCE_SECURITY,
                    details={"payload_sha256": payload_sha256},
                )
            )
            return result(message_type=None)

        root = tree.getroot()
        if not isinstance(root.tag, str):
            issues.append(
                ValidationIssue(
                    code="XML_UNEXPECTED_ROOT",
                    message="XML document has no element root",
                    path="/",
                    source=SOURCE_ROUTING,
                )
            )
            return result(message_type=None)

        root_qname = etree.QName(root)
        if root_qname.localname != "Document":
            issues.append(
                ValidationIssue(
                    code="UNEXPECTED_ROOT_ELEMENT",
                    message=f"expected ISO 20022 Document root, found {root_qname.localname!r}",
                    path=f"/{root_qname.localname}",
                    source=SOURCE_ROUTING,
                    details={"namespace": root_qname.namespace},
                )
            )
            return result(message_type=None)

        message_type = MESSAGE_TYPE_BY_NAMESPACE.get(root_qname.namespace or "")
        if message_type is None:
            issues.append(
                ValidationIssue(
                    code="UNSUPPORTED_MESSAGE_NAMESPACE",
                    message=(
                        f"unsupported ISO 20022 namespace: {root_qname.namespace!r}; "
                        f"supported versions: {', '.join(SUPPORTED_MESSAGE_TYPES)}"
                    ),
                    path="/Document",
                    source=SOURCE_ROUTING,
                    details={"namespace": root_qname.namespace},
                )
            )
            return result(message_type=None)

        if expected_type is not None and expected_type != message_type:
            routing_ok = False
            issues.append(
                ValidationIssue(
                    code="UNEXPECTED_MESSAGE_TYPE",
                    message=(
                        f"expected {expected_type}, but the document namespace identifies {message_type}"
                    ),
                    path="/Document",
                    source=SOURCE_ROUTING,
                    details={"expected": expected_type, "actual": message_type},
                )
            )

        xsd_ok, xsd_issues = self._validate_xsd(message_type, tree)
        issues.extend(xsd_issues)
        xsd_checked = not any(issue.code == "XSD_SCHEMA_UNAVAILABLE" for issue in xsd_issues)

        canonical: CanonicalPayment | None = None
        if xsd_checked:
            try:
                canonical = _extract_canonical(message_type, root, payload_sha256)
            except Exception as exc:  # never let one odd message crash the gateway
                issues.append(
                    ValidationIssue(
                        code="CANONICAL_EXTRACTION_FAILED",
                        message=f"canonical extraction failed: {type(exc).__name__}: {exc}",
                        path="/Document",
                        source=SOURCE_PROCESSING,
                        details={"exception_type": type(exc).__name__},
                    )
                )

        business_checked = False
        business_ok = False
        if xsd_ok and canonical is not None:
            business_checked = True
            try:
                raw_issues = selected_validator(message_type, canonical)
            except Exception as exc:
                business_issues = [
                    ValidationIssue(
                        code="BUSINESS_VALIDATOR_ERROR",
                        message=(f"business validator raised {type(exc).__name__}: {exc}"),
                        path="/canonical",
                        source=SOURCE_PROCESSING,
                        details={"exception_type": type(exc).__name__},
                    )
                ]
            else:
                business_issues = _coerce_business_issues(raw_issues)
            issues.extend(business_issues)
            business_ok = not any(issue.severity.upper() == "ERROR" for issue in business_issues)

        return result(
            message_type=message_type,
            xsd_checked=xsd_checked,
            xsd_ok=xsd_ok,
            business_checked=business_checked,
            business_ok=business_ok,
            canonical=canonical,
        )

    def parse(
        self,
        xml: str | bytes | bytearray,
        expected_type: str | None = None,
        *,
        business_validator: BusinessValidator | None = None,
    ) -> CanonicalPayment:
        """Validate and return the canonical payment, raising on any error."""

        result = self.validate(
            xml,
            expected_type,
            business_validator=business_validator,
        )
        if not result.valid or result.canonical is None:
            raise ISO20022ValidationError(result)
        return result.canonical

    # -- ingestion -----------------------------------------------------------

    def ingest(
        self,
        xml: str | bytes | bytearray,
        direction: str = "INBOUND",
        expected_type: str | None = None,
    ) -> IngestResult:
        """Validate a message and persist its lifecycle row in ``iso_messages``.

        The record id is deterministic for ``(direction, payload)`` and the
        row is upserted, so re-ingesting an identical message refreshes the
        same record instead of creating a duplicate.  The deterministic
        correlation id groups messages that share an end-to-end, UETR,
        transaction, original-message or message identifier.
        """

        normalized_direction = _normalize_direction(direction)
        payload_bytes = _payload_bytes(xml)
        payload_sha256 = sha256_hex(payload_bytes)
        record_id = _record_id(normalized_direction, payload_sha256)
        validation = self.validate(xml, expected_type)
        status = _lifecycle_status(validation)
        canonical = validation.canonical
        msg_type = validation.message_type or UNKNOWN_MESSAGE_TYPE
        msg_id = canonical.message_id if canonical is not None else None
        transaction_id = canonical.transaction_id if canonical is not None else None
        created_at = isoformat_utc(utcnow())

        validation_payload = validation.as_dict()
        validation_payload.update(
            {
                "direction": normalized_direction,
                "record_id": record_id,
                "stored_message_type": msg_type,
                "msg_id": msg_id,
                "transaction_id": transaction_id,
                "lifecycle": {
                    "initial_status": LIFECYCLE_RECEIVED,
                    "final_status": status,
                    "terminal": status in TERMINAL_STATUSES,
                    "events": [
                        {"status": LIFECYCLE_RECEIVED, "at": created_at},
                        {"status": status, "at": created_at},
                    ],
                },
            }
        )
        validation_json = canonical_json(validation_payload)

        stored = False
        reused_existing = False
        if self.store is not None:
            with self.store.transaction():
                existing = self.store.query_one("SELECT id FROM iso_messages WHERE id=?", (record_id,))
                reused_existing = existing is not None
                self.store.execute(
                    "INSERT OR REPLACE INTO iso_messages("
                    "id, transaction_id, msg_id, msg_type, direction, status, "
                    "payload_xml, validation_json, created_at"
                    ") VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        record_id,
                        transaction_id,
                        msg_id,
                        msg_type,
                        normalized_direction,
                        status,
                        _payload_text(xml),
                        validation_json,
                        created_at,
                    ),
                )
            stored = True

        return IngestResult(
            record_id=record_id,
            stored=stored,
            reused_existing=reused_existing,
            accepted=validation.valid,
            status=status,
            direction=normalized_direction,
            message_type=msg_type,
            msg_id=msg_id,
            transaction_id=transaction_id,
            correlation_id=validation.correlation_id,
            canonical=canonical,
            validation=validation,
        )

    def ingest_pain001(
        self,
        xml: str | bytes | bytearray,
        direction: str = "INBOUND",
    ) -> IngestResult:
        """Convenience provider entry point pinned to pain.001.001.09."""

        return self.ingest(xml, direction, expected_type=PAIN_001_001_09)

    # -- retrieval and lifecycle --------------------------------------------

    def _require_store(self) -> Store:
        if self.store is None:
            raise ISO20022Error("ISO20022Service has no Store configured")
        return self.store

    @staticmethod
    def _row_to_message(row: Any) -> StoredMessage:
        try:
            validation = json.loads(row["validation_json"])
        except (TypeError, ValueError):
            validation = {}
        if not isinstance(validation, dict):
            validation = {"unparsed_validation": validation}
        return StoredMessage(
            id=row["id"],
            transaction_id=row["transaction_id"],
            msg_id=row["msg_id"],
            msg_type=row["msg_type"],
            direction=row["direction"],
            status=row["status"],
            payload_xml=row["payload_xml"],
            validation=validation,
            created_at=row["created_at"],
        )

    def get_message(self, record_id: str) -> StoredMessage | None:
        """Return one message by deterministic record id."""

        store = self._require_store()
        row = store.query_one("SELECT * FROM iso_messages WHERE id=?", (record_id,))
        return self._row_to_message(row) if row is not None else None

    def get_by_transaction_id(self, transaction_id: str) -> list[StoredMessage]:
        """Return all messages whose extracted ``transaction_id`` matches."""

        store = self._require_store()
        rows = store.query_all(
            "SELECT * FROM iso_messages WHERE transaction_id=? ORDER BY created_at, id",
            (transaction_id,),
        )
        return [self._row_to_message(row) for row in rows]

    def get_by_message_id(self, msg_id: str) -> list[StoredMessage]:
        """Return all messages whose ``GrpHdr/MsgId`` matches."""

        store = self._require_store()
        rows = store.query_all(
            "SELECT * FROM iso_messages WHERE msg_id=? ORDER BY created_at, id",
            (msg_id,),
        )
        return [self._row_to_message(row) for row in rows]

    def list_messages(
        self,
        *,
        status: str | None = None,
        msg_type: str | None = None,
        direction: str | None = None,
        transaction_id: str | None = None,
    ) -> list[StoredMessage]:
        """List stored messages with optional filters."""

        store = self._require_store()
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status=?")
            params.append(status.upper())
        if msg_type is not None:
            clauses.append("msg_type=?")
            params.append(msg_type)
        if direction is not None:
            clauses.append("direction=?")
            params.append(direction.upper())
        if transaction_id is not None:
            clauses.append("transaction_id=?")
            params.append(transaction_id)
        sql = "SELECT * FROM iso_messages"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at, id"
        return [self._row_to_message(row) for row in store.query_all(sql, tuple(params))]

    def get_by_correlation_id(self, correlation_id: str) -> list[StoredMessage]:
        """Return all messages carrying a deterministic correlation id."""

        return [message for message in self.list_messages() if message.correlation_id == correlation_id]

    def get_by_end_to_end_id(self, end_to_end_id: str) -> list[StoredMessage]:
        """Return all messages referencing an end-to-end id anywhere in canonical data."""

        matches: list[StoredMessage] = []
        for message in self.list_messages():
            canonical = message.canonical or {}
            candidates = [canonical.get("end_to_end_id")]
            transactions = canonical.get("transactions")
            if isinstance(transactions, list):
                candidates.extend(
                    transaction.get("end_to_end_id")
                    for transaction in transactions
                    if isinstance(transaction, Mapping)
                )
            if end_to_end_id in candidates:
                matches.append(message)
        return matches

    def get_by_reference(self, reference: str) -> list[StoredMessage]:
        """Return messages matching any extracted transaction/message/account reference."""

        matches: list[StoredMessage] = []
        for message in self.list_messages():
            canonical = message.canonical or {}
            if reference in (message.transaction_id, message.msg_id):
                matches.append(message)
                continue
            if reference in (
                message.validation.get("correlation_id"),
                message.validation.get("correlation_anchor"),
            ):
                matches.append(message)
                continue
            candidates = {
                canonical.get("message_id"),
                canonical.get("transaction_id"),
                canonical.get("end_to_end_id"),
                canonical.get("uetr"),
                canonical.get("original_message_id"),
                canonical.get("correlation_id"),
            }
            references = canonical.get("references")
            accounts = canonical.get("accounts")
            transactions = canonical.get("transactions")
            if reference in candidates:
                matches.append(message)
                continue
            if isinstance(references, list) and reference in references:
                matches.append(message)
                continue
            if isinstance(accounts, list) and reference in accounts:
                matches.append(message)
                continue
            if isinstance(transactions, list):
                matched_transaction = False
                for transaction in transactions:
                    if not isinstance(transaction, Mapping):
                        continue
                    if reference in (
                        transaction.get("transaction_id"),
                        transaction.get("end_to_end_id"),
                        transaction.get("instr_id"),
                        transaction.get("uetr"),
                    ):
                        matched_transaction = True
                        break
                if matched_transaction:
                    matches.append(message)
        return matches

    def get_lifecycle(self, record_id: str) -> LifecycleState | None:
        """Return lifecycle state for a record, or ``None`` when it is unknown."""

        message = self.get_message(record_id)
        if message is None:
            return None
        issues = message.validation.get("issues")
        issue_codes: list[str] = []
        if isinstance(issues, list):
            for issue in issues:
                if isinstance(issue, Mapping) and issue.get("code"):
                    issue_codes.append(str(issue["code"]))
        status = message.status.upper()
        return LifecycleState(
            record_id=message.id,
            status=status,
            terminal=status in TERMINAL_STATUSES,
            allowed_transitions=LIFECYCLE_TRANSITIONS.get(status, ()),
            direction=message.direction,
            message_type=message.msg_type,
            msg_id=message.msg_id,
            transaction_id=message.transaction_id,
            correlation_id=message.correlation_id,
            valid=message.valid,
            issue_codes=tuple(issue_codes),
        )

    def check_lifecycle(self, record_id: str, expected_status: str | None = None) -> bool:
        """Check that a record exists in a terminal state, optionally a specific one."""

        state = self.get_lifecycle(record_id)
        if state is None:
            return False
        if expected_status is None:
            return state.terminal
        return state.status == expected_status.strip().upper()


# ---------------------------------------------------------------------------
# Small module-level helpers for ingestion
# ---------------------------------------------------------------------------


def _normalize_direction(direction: str) -> str:
    if not isinstance(direction, str) or not direction.strip():
        raise ValueError("direction must be a non-empty string")
    return direction.strip().upper()


def _record_id(direction: str, payload_sha256: str) -> str:
    return "ISO-" + sha256_hex(f"{direction}:{payload_sha256}")[2:22].upper()


def _lifecycle_status(result: ValidationResult) -> str:
    if result.valid:
        return LIFECYCLE_VALIDATED
    if any(issue.source == SOURCE_PROCESSING for issue in result.issues):
        return LIFECYCLE_FAILED
    return LIFECYCLE_REJECTED


__all__ = [
    "ACCOUNT_OR_REFERENCE_CORRELATION_MESSAGE_TYPES",
    "AMOUNT_REQUIRED_MESSAGE_TYPES",
    "BusinessValidator",
    "CAMT_053_001_08",
    "CanonicalPayment",
    "CanonicalTransaction",
    "DEFAULT_SCHEMA_DIR",
    "IngestResult",
    "ISO20022Error",
    "ISO20022SchemaError",
    "ISO20022Service",
    "ISO20022ValidationError",
    "LIFECYCLE_FAILED",
    "LIFECYCLE_RECEIVED",
    "LIFECYCLE_REJECTED",
    "LIFECYCLE_VALIDATED",
    "LifecycleState",
    "MESSAGE_NAMESPACES",
    "MESSAGE_TYPE_BY_NAMESPACE",
    "PACS_002_001_10",
    "PACS_004_001_09",
    "PACS_008_001_08",
    "PACS_009_001_08",
    "PACS_028_001_03",
    "PAIN_001_001_09",
    "PAIN_002_001_10",
    "Party",
    "REFERENCE_CORRELATION_MESSAGE_TYPES",
    "SOURCE_BUSINESS",
    "SOURCE_PROCESSING",
    "SOURCE_ROUTING",
    "SOURCE_SECURITY",
    "SOURCE_XML",
    "SOURCE_XSD",
    "SUPPORTED_MESSAGE_TYPES",
    "SYNTHETIC_BUSINESS_RULES_DISCLAIMER",
    "SYNTHETIC_BUSINESS_RULES_PROFILE",
    "TERMINAL_STATUSES",
    "TRANSACTION_CORRELATION_MESSAGE_TYPES",
    "StoredMessage",
    "ValidationIssue",
    "ValidationResult",
    "synthetic_business_validator",
]
