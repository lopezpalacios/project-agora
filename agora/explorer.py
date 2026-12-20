"""Read-only platform exploration and live topology data.

The explorer is an audit/operations surface. All endpoints that call these
functions require an actor with ``audit.read`` or ``reconciliation.run``; the
HTTP layer enforces that before any data is returned. It deliberately reuses
the same persisted records and adapter health surfaces as the control plane so
the explorer cannot disagree with the platform it describes.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from agora.errors import AgoraError, NotFoundError, PermissionDenied, ValidationError
from agora.ids import isoformat_utc, utcnow
from agora.models import Actor, AttestationRecord
from agora.money import format_minor

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agora.app import AgoraApp

EXPLORER_ROLES = {"audit.read", "reconciliation.run"}


def require_explorer_access(actor: Actor) -> None:
    if not any(role in actor.roles for role in EXPLORER_ROLES):
        raise PermissionDenied("explorer access requires audit.read or reconciliation.run")


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _json(value: str | None) -> Any:
    if not value:
        return {}
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return {}


def _amount(minor: int | None, currency: str) -> dict[str, Any] | None:
    if minor is None:
        return None
    return {"currency": currency, "minor": minor, "formatted": format_minor(minor, currency)}


def _deployed_address(value: str | None) -> str | None:
    return value if value and value.startswith("0x") else None


def _blockscout_base() -> str | None:
    base = os.environ.get("AGORA_BLOCKSCOUT_URL", "").strip().rstrip("/")
    if not base:
        return None
    parsed = urlparse(base)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return base


def _payment_for_correlation(store, correlation_id: str) -> dict[str, Any] | None:
    row = store.query_one(
        "SELECT id,transaction_id FROM payments WHERE correlation_id=? OR transaction_id=? "
        "ORDER BY created_at DESC LIMIT 1",
        (correlation_id, correlation_id),
    )
    if not row:
        return None
    return {"id": row["id"], "transaction_id": row["transaction_id"]}


def _payment_for_transaction(store, transaction_id: str) -> dict[str, Any] | None:
    row = store.query_one(
        "SELECT id,transaction_id FROM payments WHERE transaction_id=? LIMIT 1", (transaction_id,)
    )
    if not row:
        return None
    return {"id": row["id"], "transaction_id": row["transaction_id"]}


def _payment_hit(store, row) -> dict[str, Any]:
    record = _json(row["record_json"])
    instruction = record.get("instruction") or {}
    metadata = record.get("metadata") or {}
    source_currency = record.get("instruction", {}).get("source_currency") or instruction.get(
        "source_currency"
    )
    delivery_currency = record.get("instruction", {}).get("delivery_currency") or instruction.get(
        "delivery_currency"
    )
    source_minor = record.get("source_amount_minor")
    delivery_minor = record.get("delivery_amount_minor")
    return {
        "kind": "payment",
        "id": row["id"],
        "transaction_id": row["transaction_id"],
        "correlation_id": record.get("correlation_id"),
        "state": row["state"],
        "flow": row["flow"],
        "title": instruction.get("payment_reference") or row["transaction_id"],
        "subtitle": f"{row['transaction_id']} · {row['flow']} · {row['state']}",
        "payment_reference": instruction.get("payment_reference"),
        "source_currency": source_currency,
        "source_amount_minor": source_minor,
        "source_amount": _amount(source_minor, source_currency) if source_currency else None,
        "delivery_currency": delivery_currency,
        "delivery_amount_minor": delivery_minor,
        "delivery_amount": _amount(delivery_minor, delivery_currency)
        if delivery_currency and delivery_minor is not None
        else None,
        "created_at": row["created_at"],
        "reconciliation_status": (metadata.get("last_reconciliation") or {}).get("status"),
        "evidence_count": len(metadata.get("evidence_chain") or []),
    }


def _token_operation_view(store, row) -> dict[str, Any]:
    issuer = store.get_legal_issuer(row["legal_issuer_id"])
    currency = issuer.currency.value if issuer else None
    metadata = _json(row["metadata_json"])
    return {
        "kind": "token_operation",
        "id": row["id"],
        "correlation_id": row["correlation_id"],
        "legal_issuer_id": row["legal_issuer_id"],
        "operation": row["operation"],
        "source_account_id": row["source_account_id"],
        "destination_account_id": row["destination_account_id"],
        "amount_minor": row["amount_minor"],
        "amount": _amount(row["amount_minor"], currency) if currency else None,
        "adapter": row["adapter"],
        "external_ref": row["external_ref"],
        "status": row["status"],
        "metadata": metadata,
        "created_at": row["created_at"],
        "payment": _payment_for_correlation(store, row["correlation_id"]),
        "title": f"{row['operation']} {row['legal_issuer_id']}",
        "subtitle": f"{row['id']} · {row['external_ref']} · {row['status']}",
    }


def _attestation_hit(store, row) -> dict[str, Any]:
    record = _json(row["payload_json"])
    return {
        "kind": "attestation",
        "uid": row["uid"],
        "id": row["uid"],
        "schema_name": row["schema_name"],
        "transaction_id": row["transaction_id"],
        "mode": record.get("mode"),
        "title": row["schema_name"],
        "subtitle": f"{row['uid']} · {record.get('mode', 'unknown')}",
        "created_at": row["created_at"],
        "revoked_at": row["revoked_at"],
        "expires_at": record.get("expires_at"),
        "tx_hash": record.get("tx_hash"),
        "payment": _payment_for_transaction(store, row["transaction_id"]),
        "data": record.get("data") or {},
    }


def _iso_hit(row) -> dict[str, Any]:
    validation = _json(row["validation_json"])
    return {
        "kind": "iso_message",
        "id": row["id"],
        "record_id": row["id"],
        "transaction_id": row["transaction_id"],
        "msg_id": row["msg_id"],
        "msg_type": row["msg_type"],
        "direction": row["direction"],
        "status": row["status"],
        "title": f"{row['msg_type']} · {row['msg_id']}",
        "subtitle": f"{row['id']} · {row['transaction_id']} · {row['status']}",
        "created_at": row["created_at"],
        "correlation_id": validation.get("correlation_id"),
        "valid": validation.get("valid"),
    }


def _account_hit(app: AgoraApp, account) -> dict[str, Any]:
    bank_balance = app.ledger.deposit_balance(account.account_id)
    return {
        "kind": "account",
        "id": account.account_id,
        "account_id": account.account_id,
        "participant_id": account.participant_id,
        "legal_issuer_id": account.legal_issuer_id,
        "currency": account.currency.value,
        "status": account.status.value,
        "booked_deposit_minor": bank_balance,
        "booked_deposit": _amount(bank_balance, account.currency.value),
        "title": account.account_id,
        "subtitle": f"{account.participant_id} · {account.legal_issuer_id} · {account.currency.value}",
    }


def _issuer_hit(issuer) -> dict[str, Any]:
    return {
        "kind": "legal_issuer",
        "id": issuer.id,
        "currency": issuer.currency.value,
        "booking_centre_id": issuer.booking_centre_id,
        "notary_identity": issuer.notary_identity,
        "status": issuer.status.value,
        "auto_finality": issuer.auto_finality,
        "token_address": _deployed_address(issuer.noto_deployment_id),
        "title": issuer.id,
        "subtitle": f"{issuer.currency.value} · {issuer.booking_centre_id} · {issuer.notary_identity}",
    }


def search(app: AgoraApp, query: str, *, limit: int = 25) -> dict[str, Any]:
    """Find explorer records across the control-plane store."""
    q = (query or "").strip()
    if len(q) < 2:
        raise ValidationError("search query must contain at least 2 characters")
    if len(q) > 200:
        raise ValidationError("search query is too long")
    limit = max(1, min(int(limit), 100))
    pattern = _like(q)
    store = app.store
    groups: dict[str, list[dict[str, Any]]] = {
        "payments": [],
        "token_operations": [],
        "attestations": [],
        "iso_messages": [],
        "accounts": [],
        "issuers": [],
    }

    payment_rows = store.query_all(
        "SELECT id,transaction_id,state,flow,created_at,record_json FROM payments "
        "WHERE id LIKE ? ESCAPE '\\' OR transaction_id LIKE ? ESCAPE '\\' "
        "OR correlation_id LIKE ? ESCAPE '\\' OR record_json LIKE ? ESCAPE '\\' "
        "ORDER BY created_at DESC LIMIT ?",
        (pattern, pattern, pattern, pattern, limit),
    )
    groups["payments"] = [_payment_hit(store, row) for row in payment_rows]

    operation_rows = store.query_all(
        "SELECT * FROM token_operations WHERE id LIKE ? ESCAPE '\\' "
        "OR correlation_id LIKE ? ESCAPE '\\' OR external_ref LIKE ? ESCAPE '\\' "
        "OR legal_issuer_id LIKE ? ESCAPE '\\' OR source_account_id LIKE ? ESCAPE '\\' "
        "OR destination_account_id LIKE ? ESCAPE '\\' OR metadata_json LIKE ? ESCAPE '\\' "
        "ORDER BY created_at DESC LIMIT ?",
        (pattern, pattern, pattern, pattern, pattern, pattern, pattern, limit),
    )
    groups["token_operations"] = [_token_operation_view(store, row) for row in operation_rows]

    attestation_rows = store.query_all(
        "SELECT * FROM attestations WHERE uid LIKE ? ESCAPE '\\' OR schema_name LIKE ? ESCAPE '\\' "
        "OR transaction_id LIKE ? ESCAPE '\\' OR payload_json LIKE ? ESCAPE '\\' "
        "ORDER BY created_at DESC LIMIT ?",
        (pattern, pattern, pattern, pattern, limit),
    )
    groups["attestations"] = [_attestation_hit(store, row) for row in attestation_rows]

    iso_rows = store.query_all(
        "SELECT * FROM iso_messages WHERE id LIKE ? ESCAPE '\\' OR transaction_id LIKE ? ESCAPE '\\' "
        "OR msg_id LIKE ? ESCAPE '\\' OR msg_type LIKE ? ESCAPE '\\' OR status LIKE ? ESCAPE '\\' "
        "OR payload_xml LIKE ? ESCAPE '\\' OR validation_json LIKE ? ESCAPE '\\' "
        "ORDER BY created_at DESC LIMIT ?",
        (pattern, pattern, pattern, pattern, pattern, pattern, pattern, limit),
    )
    groups["iso_messages"] = [_iso_hit(row) for row in iso_rows]

    needle = q.lower()
    for account in store.list_accounts():
        if (
            needle in account.account_id.lower()
            or needle in account.participant_id.lower()
            or needle in account.legal_issuer_id.lower()
        ):
            groups["accounts"].append(_account_hit(app, account))
            if len(groups["accounts"]) >= limit:
                break
    for issuer in store.list_legal_issuers():
        if (
            needle in issuer.id.lower()
            or needle in issuer.currency.value.lower()
            or needle in issuer.booking_centre_id.lower()
            or needle in issuer.notary_identity.lower()
        ):
            groups["issuers"].append(_issuer_hit(issuer))
            if len(groups["issuers"]) >= limit:
                break

    counts = {name: len(items) for name, items in groups.items()}
    return {
        "query": q,
        "limit": limit,
        "groups": groups,
        "counts": counts,
        "total": sum(counts.values()),
    }


def payment_detail(app: AgoraApp, payment_id: str) -> dict[str, Any]:
    payment = app.store.get_payment(payment_id)
    if not payment:
        raise NotFoundError(f"unknown payment: {payment_id}")
    metadata = dict(payment.metadata)
    quote = app.payments.get_quote_for_payment(payment)
    quote_view = app.fx.quote_view(quote, payment.source_amount_minor) if quote else None
    events = app.store.payment_events(payment.id)

    stored_evidence = app.evidence.list_for_transaction(payment.transaction_id)
    chain_meta = {item.get("uid"): item for item in (metadata.get("evidence_chain") or [])}
    evidence: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in stored_evidence:
        item = record.model_dump(mode="json")
        item["tx_hash"] = item.get("tx_hash") or (chain_meta.get(record.uid) or {}).get("tx_hash")
        item["chain_reference"] = chain_meta.get(record.uid) or {}
        evidence.append(item)
        seen.add(record.uid)
    for uid, chain_item in chain_meta.items():
        if uid not in seen:
            evidence.append(
                {
                    "uid": uid,
                    "schema_name": chain_item.get("schema"),
                    "mode": chain_item.get("mode"),
                    "tx_hash": chain_item.get("tx_hash"),
                    "chain_reference": chain_item,
                    "unmirrored": True,
                }
            )

    operation_rows = app.store.query_all(
        "SELECT * FROM token_operations WHERE correlation_id=? ORDER BY created_at",
        (payment.correlation_id,),
    )
    token_operations = [_token_operation_view(app.store, row) for row in operation_rows]
    confirmations = [c.model_dump(mode="json") for c in app.store.get_confirmations(payment.transaction_id)]
    journals = app.ledger.journals(payment.transaction_id)

    reconciliation = metadata.get("last_reconciliation")
    reconciliation_detail = None
    if reconciliation and reconciliation.get("run_id"):
        try:
            reconciliation_detail = app.reconciliation.get_run(reconciliation["run_id"])
        except AgoraError:
            reconciliation_detail = None

    pvp = None
    if metadata.get("pvp_handle_id"):
        pvp = {
            "handle_id": metadata.get("pvp_handle_id"),
            "prepare": metadata.get("pvp_prepare"),
            "prepare_status": (metadata.get("pvp_prepare") or {}).get("status")
            if isinstance(metadata.get("pvp_prepare"), dict)
            else None,
        }

    return {
        "kind": "payment",
        "payment": payment.model_dump(mode="json"),
        "summary": {
            "id": payment.id,
            "transaction_id": payment.transaction_id,
            "correlation_id": payment.correlation_id,
            "state": payment.state.value,
            "flow": payment.flow.value,
            "payment_reference": payment.instruction.payment_reference,
            "originating_corporate": payment.instruction.originating_corporate,
            "beneficiary_corporate": payment.instruction.beneficiary_corporate,
            "source_account_id": payment.source_account_id,
            "beneficiary_account_id": payment.beneficiary_account_id,
            "source_legal_issuer_id": payment.source_legal_issuer_id,
            "delivery_legal_issuer_id": payment.delivery_legal_issuer_id,
            "source_amount": _amount(payment.source_amount_minor, payment.instruction.source_currency.value),
            "delivery_amount": _amount(
                payment.delivery_amount_minor, payment.instruction.delivery_currency.value
            )
            if payment.delivery_amount_minor is not None
            else None,
            "created_at": payment.created_at.isoformat(),
            "updated_at": payment.updated_at.isoformat(),
            "rejection_reason": payment.rejection_reason,
        },
        "instruction": payment.instruction.model_dump(mode="json"),
        "quote": quote_view,
        "events": events,
        "evidence": evidence,
        "token_operations": token_operations,
        "token_receipts": metadata.get("token_receipts") or [],
        "journals": journals,
        "confirmations": confirmations,
        "compliance": metadata.get("compliance"),
        "pvp": pvp,
        "reconciliation": {
            "last": reconciliation,
            "run": reconciliation_detail,
        },
        "block_explorer": {"base_url": _blockscout_base()},
        "metadata": metadata,
    }


def evidence_detail(app: AgoraApp, uid: str) -> dict[str, Any]:
    row = app.store.query_one("SELECT * FROM attestations WHERE uid=?", (uid,))
    if not row:
        raise NotFoundError(f"unknown attestation: {uid}")
    record = AttestationRecord.model_validate_json(row["payload_json"])
    verification: dict[str, Any]
    try:
        verification = app.evidence.verify(uid)
    except Exception as exc:  # verification is a live external call in real mode
        verification = {"valid": None, "reasons": [], "error": str(exc)}
    return {
        "kind": "attestation",
        "attestation": record.model_dump(mode="json"),
        "stored": {
            "uid": row["uid"],
            "schema_name": row["schema_name"],
            "transaction_id": row["transaction_id"],
            "revoked_at": row["revoked_at"],
            "created_at": row["created_at"],
        },
        "verification": verification,
        "payment": _payment_for_transaction(app.store, record.transaction_id),
        "block_explorer": {"base_url": _blockscout_base()},
    }


def token_operation_detail(app: AgoraApp, operation_id: str) -> dict[str, Any]:
    row = app.store.query_one("SELECT * FROM token_operations WHERE id=?", (operation_id,))
    if not row:
        raise NotFoundError(f"unknown token operation: {operation_id}")
    view = _token_operation_view(app.store, row)
    view["journals"] = [
        dict(row)
        for row in app.store.query_all(
            "SELECT * FROM bank_journals WHERE correlation_id=? ORDER BY created_at",
            (row["correlation_id"],),
        )
    ]
    view["block_explorer"] = {"base_url": _blockscout_base()}
    return view


def iso_detail(app: AgoraApp, record_id: str) -> dict[str, Any]:
    if app.iso is None:
        raise NotFoundError("ISO 20022 gateway is not configured")
    message = app.iso.get_message(record_id)
    if message is None:
        raise NotFoundError(f"unknown ISO 20022 message: {record_id}")
    record = message.as_dict()
    correlation_id = record.get("correlation_id")
    correlations = []
    if correlation_id:
        correlations = [m.as_dict() for m in app.iso.get_by_correlation_id(correlation_id)]
    return {
        "kind": "iso_message",
        "record": record,
        "lifecycle": app.iso.get_lifecycle(record_id).as_dict(),
        "correlations": correlations,
        "block_explorer": {"base_url": _blockscout_base()},
    }


def _node_roles(app: AgoraApp) -> dict[str, dict[str, Any]]:
    roles: dict[str, dict[str, Any]] = {}
    for issuer in app.store.list_legal_issuers():
        if "@" in issuer.notary_identity:
            node = issuer.notary_identity.rsplit("@", 1)[1]
            roles.setdefault(node, {"notaries": [], "participants": [], "orchestrator": False})[
                "notaries"
            ].append(issuer.id)
    for participant_id, identity in app.config.paladin.participant_identities.items():
        if "@" in identity:
            node = identity.rsplit("@", 1)[1]
            roles.setdefault(node, {"notaries": [], "participants": [], "orchestrator": False})[
                "participants"
            ].append(participant_id)
    orchestrator = app.config.evidence.orchestrator_identity
    if "@" in orchestrator:
        node = orchestrator.rsplit("@", 1)[1]
        roles.setdefault(node, {"notaries": [], "participants": [], "orchestrator": False})[
            "orchestrator"
        ] = True
    return roles


def topology_snapshot(app: AgoraApp) -> dict[str, Any]:
    """Return a live logical topology assembled from store and adapter data."""
    now = isoformat_utc(utcnow())
    try:
        network = app.tokens.describe_network()
    except Exception as exc:
        network = {
            "adapter": app.tokens.name,
            "mode": "unknown",
            "network_id": app.tokens.network_id,
            "atomic_pvp": app.tokens.supports_atomic_pvp,
            "status": "unavailable",
            "tokens": {},
            "chain_nodes": [],
            "eas": None,
            "pente_groups": 0,
            "errors": [f"describe_network: {exc}"],
        }

    roles = _node_roles(app)
    simulated = bool(network.get("simulated"))
    status_by_name = {
        node.get("name"): node for node in (network.get("chain_nodes") or []) if node.get("name")
    }
    node_names = [] if simulated else sorted(set(roles) | set(status_by_name))
    nodes = []
    for name in node_names:
        status = status_by_name.get(name) or {}
        node_roles = roles.get(name) or {"notaries": [], "participants": [], "orchestrator": False}
        nodes.append(
            {
                "id": name,
                "status": status.get("status", "unknown"),
                "block_number": status.get("block_number"),
                "chain_id": status.get("chain_id"),
                "latency_ms": status.get("latency_ms"),
                "error": status.get("error"),
                "notaries": node_roles["notaries"],
                "participants": node_roles["participants"],
                "orchestrator": node_roles["orchestrator"],
            }
        )

    token_meta = network.get("tokens") or {}
    issuers = []
    for issuer in app.store.list_legal_issuers():
        meta = token_meta.get(issuer.id) or {}
        accounts = [a for a in app.store.list_accounts() if a.legal_issuer_id == issuer.id]
        supply = meta.get("supply")
        if supply is None and issuer.noto_deployment_id:
            supply = None
        issuers.append(
            {
                "id": issuer.id,
                "currency": issuer.currency.value,
                "booking_centre_id": issuer.booking_centre_id,
                "notary_identity": issuer.notary_identity,
                "token_address": None
                if simulated
                else (meta.get("address") or _deployed_address(issuer.noto_deployment_id)),
                "token_symbol": meta.get("symbol"),
                "token_name": meta.get("name"),
                "token_deployed_tx": meta.get("deployed_tx"),
                "supply_minor": int(supply) if supply is not None else None,
                "supply": _amount(int(supply), issuer.currency.value) if supply is not None else None,
                "account_count": len(accounts),
                "auto_finality": issuer.auto_finality,
            }
        )

    participants = []
    for participant in app.store.list_participants():
        accounts = app.store.list_accounts(participant.id)
        account_views = []
        total_by_currency: dict[str, int] = {}
        for account in accounts:
            balance = app.ledger.deposit_balance(account.account_id)
            total_by_currency[account.currency.value] = (
                total_by_currency.get(account.currency.value, 0) + balance
            )
            account_views.append(
                {
                    "account_id": account.account_id,
                    "currency": account.currency.value,
                    "legal_issuer_id": account.legal_issuer_id,
                    "booked_deposit_minor": balance,
                    "booked_deposit": _amount(balance, account.currency.value),
                }
            )
        participants.append(
            {
                "id": participant.id,
                "name": participant.name,
                "type": participant.type.value,
                "legal_entity_id": participant.legal_entity_id,
                "primary_booking_centre": participant.primary_booking_centre,
                "accounts": account_views,
                "account_count": len(account_views),
                "booked_deposits": [
                    _amount(minor, currency) for currency, minor in sorted(total_by_currency.items())
                ],
            }
        )

    payments = app.store.list_payments()
    by_state: dict[str, int] = {}
    by_flow: dict[str, int] = {}
    for payment in payments:
        by_state[payment.state.value] = by_state.get(payment.state.value, 0) + 1
        by_flow[payment.flow.value] = by_flow.get(payment.flow.value, 0) + 1
    runs = app.store.query_all(
        "SELECT id,status,payload_json,created_at FROM reconciliation_runs ORDER BY created_at DESC LIMIT 1"
    )
    latest_reconciliation = None
    if runs:
        run = runs[0]
        payload = _json(run["payload_json"])
        latest_reconciliation = {
            "id": payload.get("id", run["id"]),
            "status": payload.get("status", run["status"]),
            "finding_count": payload.get("finding_count"),
            "completed_at": payload.get("completed_at", run["created_at"]),
        }

    operation_rows = app.store.query_all(
        "SELECT operation,COUNT(*) AS n FROM token_operations GROUP BY operation"
    )
    schemas = [
        {"name": row["name"], "uid": row["uid"]}
        for row in app.store.query_all("SELECT name,uid FROM schemas ORDER BY name")
    ]
    eas_info = network.get("eas") or {}
    eas = {
        "mode": app.evidence.mode,
        "deployed": bool(eas_info.get("deployed")),
        "eas_address": eas_info.get("eas"),
        "schema_registry": eas_info.get("schema_registry"),
        "schema_count": len(schemas),
    }
    health = network.get("health") or {}
    bridge = (
        None
        if simulated
        else network.get("bridge") or (health.get("bridge") if isinstance(health, dict) else None)
    )
    base_url = _blockscout_base()
    return {
        "generated_at": now,
        "environment": app.config.environment,
        "policy_version": app.config.policy_version,
        "network": {
            "adapter": network.get("adapter", app.tokens.name),
            "mode": network.get("mode", "unknown"),
            "network_id": network.get("network_id", app.tokens.network_id),
            "atomic_pvp": network.get("atomic_pvp", app.tokens.supports_atomic_pvp),
            "status": network.get("status", "unknown"),
            "simulated": simulated,
            "bridge": bridge,
            "errors": network.get("errors") or [],
        },
        "nodes": nodes,
        "issuers": issuers,
        "participants": participants,
        "tokens": token_meta,
        "evidence": {
            **eas,
            "schemas": schemas,
        },
        "privacy": {"pente_groups": network.get("pente_groups", 0)},
        "oracle": {
            "algorithm": "ed25519",
            "public_key_prefix": app.oracle.public_key_hex[:24],
            "datasets": ["fx_reference", "market_data", "fund_nav"],
        },
        "payments": {
            "total": len(payments),
            "by_state": by_state,
            "by_flow": by_flow,
        },
        "token_operations": {
            "total": sum(row["n"] for row in operation_rows),
            "by_type": {row["operation"]: row["n"] for row in operation_rows},
        },
        "latest_reconciliation": latest_reconciliation,
        "block_explorer": {"base_url": base_url},
        "notices": [
            "Logical view: links show configured ownership, account and service relationships, not consensus telemetry.",
            "The verified local lab uses node1, node2 and node3. Node 4 is the unverified future separate corporate topology.",
        ]
        + (
            []
            if network.get("simulated")
            else ["Contract addresses and network status are read through the chain bridge."]
        ),
    }
