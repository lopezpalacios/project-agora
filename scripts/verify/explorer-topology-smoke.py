#!/usr/bin/env python3
"""Read-only explorer and topology verification against the real local chain.

The source SQLite database is copied to a temporary directory first; this
script never mutates the local application database or the chain.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _copy_database(source: Path, target: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--db",
        default=str(ROOT / "network" / ".runtime" / "real-chain-agora.db"),
        help="local real-chain SQLite database (copied before use)",
    )
    parser.add_argument(
        "--output",
        default=str(ROOT / "evidence" / "explorer-topology-verification.json"),
    )
    args = parser.parse_args()
    source_db = Path(args.db)
    if not source_db.exists():
        raise SystemExit(
            f"real-chain database not found: {source_db}. "
            "Run scripts/verify/real-chain-smoke.py against the local lab first."
        )

    os.environ["AGORA_TOKEN_ADAPTER"] = "paladin"
    os.environ["AGORA_EVIDENCE_BACKEND"] = "eas"
    os.environ.setdefault("AGORA_BRIDGE_URL", "http://127.0.0.1:31900")

    from fastapi.testclient import TestClient

    from agora.api import create_api
    from agora.app import create_app

    report: dict = {
        "checked_at": datetime.now(UTC).isoformat(),
        "note": "Read-only explorer and topology verification against the synthetic local chain.",
    }
    with TemporaryDirectory(prefix="agora-explorer-smoke-") as temp_dir:
        work = Path(temp_dir)
        db_copy = work / source_db.name
        _copy_database(source_db, db_copy)
        source_key = source_db.parent / "oracle_ed25519.pem"
        key_copy = work / "oracle_ed25519.pem"
        if source_key.exists():
            shutil.copy2(source_key, key_copy)
        app = create_app(db_path=db_copy, oracle_key_path=key_copy)
        try:
            if app.tokens.name != "paladin-noto":
                raise SystemExit("explorer smoke requires AGORA_TOKEN_ADAPTER=paladin")
            if app.evidence.mode != "EAS_ONCHAIN":
                raise SystemExit("explorer smoke requires AGORA_EVIDENCE_BACKEND=eas")
            payments = app.store.list_payments()
            if not payments:
                raise SystemExit("no payments found in the real-chain database")
            payment = payments[0]
            token = app.issue_token("ACT-AUDITOR")
            client = TestClient(create_api(app))

            search = client.get(
                "/explorer/search", params={"q": payment.transaction_id}, headers=_auth(token)
            )
            if search.status_code != 200:
                raise SystemExit(f"explorer search failed: {search.status_code} {search.text}")
            search_data = search.json()
            if payment.id not in {item["id"] for item in search_data["groups"]["payments"]}:
                raise SystemExit("explorer search did not return the expected payment")

            detail_response = client.get(f"/explorer/payments/{payment.id}", headers=_auth(token))
            if detail_response.status_code != 200:
                raise SystemExit(
                    f"payment detail failed: {detail_response.status_code} {detail_response.text}"
                )
            detail = detail_response.json()
            if not detail.get("evidence"):
                raise SystemExit("payment detail has no evidence records")
            evidence_uid = detail["evidence"][0]["uid"]
            evidence_response = client.get(f"/explorer/evidence/{evidence_uid}", headers=_auth(token))
            if evidence_response.status_code != 200:
                raise SystemExit(
                    f"evidence lookup failed: {evidence_response.status_code} {evidence_response.text}"
                )
            evidence = evidence_response.json()
            if evidence.get("verification", {}).get("valid") is not True:
                raise SystemExit(f"EAS evidence was not valid: {evidence.get('verification')}")

            topology_response = client.get("/platform/topology", headers=_auth(token))
            if topology_response.status_code != 200:
                raise SystemExit(f"topology failed: {topology_response.status_code} {topology_response.text}")
            topology = topology_response.json()
            if topology["network"].get("simulated") is not False:
                raise SystemExit("topology unexpectedly reports simulated mode")
            if topology["network"].get("bridge", {}).get("status") != "ok":
                raise SystemExit("bridge health is not ok")
            token_addresses = {
                issuer["id"]: issuer["token_address"]
                for issuer in topology["issuers"]
                if issuer["token_address"]
            }
            if not token_addresses:
                raise SystemExit("topology returned no contract addresses")
            expected_nodes = [node for node in topology["nodes"] if node["status"] == "ok"]
            if not expected_nodes:
                raise SystemExit("topology returned no healthy node checks")
            graph_participants = [p for p in topology["participants"] if p["account_count"]]
            graph_edges = sum(p["account_count"] for p in graph_participants)
            explorer_page = client.get("/explorer")
            platform_page = client.get("/platform")
            if explorer_page.status_code != 200 or platform_page.status_code != 200:
                raise SystemExit("explorer/platform HTML shells did not render")
            if payment.transaction_id in explorer_page.text or payment.transaction_id in platform_page.text:
                raise SystemExit("HTML shell unexpectedly contains payment data")

            report.update(
                {
                    "adapter": app.tokens.name,
                    "evidence_mode": app.evidence.mode,
                    "network": {
                        "status": topology["network"]["status"],
                        "bridge_status": topology["network"]["bridge"]["status"],
                        "atomic_pvp": topology["network"]["atomic_pvp"],
                        "nodes": [
                            {
                                "name": node["id"],
                                "status": node["status"],
                                "block_number": node["block_number"],
                                "chain_id": node["chain_id"],
                            }
                            for node in topology["nodes"]
                        ],
                        "pente_groups": topology["privacy"]["pente_groups"],
                    },
                    "issuers": [
                        {
                            "id": issuer["id"],
                            "currency": issuer["currency"],
                            "symbol": issuer["token_symbol"],
                            "contract": issuer["token_address"],
                            "supply": issuer["supply"],
                        }
                        for issuer in topology["issuers"]
                    ],
                    "payment": {
                        "id": payment.id,
                        "transaction_id": payment.transaction_id,
                        "state": payment.state.value,
                        "flow": payment.flow.value,
                        "events": len(detail["events"]),
                        "attestations": len(detail["evidence"]),
                        "token_operations": len(detail["token_operations"]),
                        "booking_confirmations": len(detail["confirmations"]),
                        "journals": len(detail["journals"]),
                    },
                    "search": {
                        "query": payment.transaction_id,
                        "counts": search_data["counts"],
                    },
                    "evidence": {
                        "uid": evidence_uid,
                        "valid": evidence["verification"]["valid"],
                        "schema": evidence["attestation"]["schema_name"],
                    },
                    "topology": {
                        "participants": len(topology["participants"]),
                        "account_holders": len(graph_participants),
                        "graph_nodes": len(topology["issuers"]) + len(graph_participants),
                        "graph_edges": graph_edges,
                        "evidence_schemas": topology["evidence"]["schema_count"],
                        "block_explorer": topology["block_explorer"],
                    },
                    "ui_pages": {
                        "explorer": explorer_page.status_code,
                        "platform": platform_page.status_code,
                        "payment_data_in_shell": False,
                    },
                }
            )
        finally:
            app.close()

    output = Path(args.output)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
