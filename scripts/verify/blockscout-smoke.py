#!/usr/bin/env python3
"""Verify the optional local Blockscout deployment.

This script requires a running Blockscout stack and the local Besu RPC. It does
not build images, start services or index blocks. It waits until the indexer
reports healthy, then checks the UI, API, chain head and optional transaction,
contract and token lookups.

Optional 404s are recorded rather than converted into a false success: the
non-archive Besu lab may not expose historical deployment state that Blockscout
needs for complete contract/token metadata.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SOURCE_PINS = {
    "backend_tag": "v12.2.0",
    "backend_commit": "3326adfa878e0b929e85bea4e052c4ab1084cd46",
    "frontend_tag": "v2.14.0",
    "frontend_commit": "f906dfa9f701761b4f38e5b54d3391612e2e41a9",
}


def request(url: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def json_body(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def optional_json(url: str) -> dict[str, Any]:
    status, raw = request(url)
    body = json_body(raw)
    return {"http_status": status, "data": body if isinstance(body, dict) else raw[:2000]}


def wait_for_health(base_url: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            status, raw = request(base_url + "/api/health")
        except (urllib.error.URLError, OSError) as exc:
            last = str(exc)
            time.sleep(5)
            continue
        body = json_body(raw)
        if status == 200 and isinstance(body, dict) and body.get("healthy") is True:
            return body
        last = f"HTTP {status}: {raw[:300]}"
        time.sleep(5)
    raise SystemExit(f"Blockscout did not become healthy within {timeout}s: {last}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:4000")
    parser.add_argument("--rpc-url", default="http://127.0.0.1:31545")
    parser.add_argument("--transaction-hash")
    parser.add_argument("--contract-address")
    parser.add_argument("--token-address")
    parser.add_argument("--wait-seconds", type=int, default=300)
    parser.add_argument(
        "--output",
        default=str(ROOT / "evidence" / "blockscout-verification.json"),
    )
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    rpc = args.rpc_url.rstrip("/")

    health = wait_for_health(base, args.wait_seconds)
    liveness = optional_json(base + "/api/health/liveness")
    readiness = optional_json(base + "/api/health/readiness")
    stats = optional_json(base + "/api/v2/stats")

    ui_status, ui_html = request(base + "/")
    blocks_status, blocks_raw = request(base + "/api/v2/blocks")
    blocks = json_body(blocks_raw)
    items = blocks.get("items", []) if isinstance(blocks, dict) else []
    latest_indexed = items[0].get("height") if items and isinstance(items[0], dict) else None

    chain_id_status, chain_id_raw = request(
        rpc,
        method="POST",
        body={"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []},
    )
    head_status, head_raw = request(
        rpc,
        method="POST",
        body={"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []},
    )
    chain_id_body = json_body(chain_id_raw) or {}
    head_body = json_body(head_raw) or {}
    chain_id = (
        int(chain_id_body["result"], 16)
        if chain_id_status == 200 and isinstance(chain_id_body, dict) and "result" in chain_id_body
        else None
    )
    chain_head = (
        int(head_body["result"], 16)
        if head_status == 200 and isinstance(head_body, dict) and "result" in head_body
        else None
    )

    final_health_status, final_health_raw = request(base + "/api/health")
    final_health = json_body(final_health_raw)
    report: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "base_url": base,
        "source_pins": SOURCE_PINS,
        "mode": "reduced: no TRACE, no archive, no internal transactions/rewards/pending/archival balances",
        "health": {
            "liveness": liveness,
            "readiness": readiness,
            "healthy_snapshot": final_health
            if final_health_status == 200 and isinstance(final_health, dict)
            else health,
        },
        "ui": {
            "http_status": ui_status,
            "contains_blockscout": "Blockscout" in ui_html,
            "contains_agora_network_name": "Agora" in ui_html,
        },
        "api": {
            "stats": stats,
            "latest_blocks_http_status": blocks_status,
            "latest_indexed_block": latest_indexed,
            "chain": {
                "chain_id": chain_id,
                "head": chain_head,
                "index_lag_blocks": chain_head - latest_indexed
                if chain_head is not None and latest_indexed is not None
                else None,
            },
        },
        "limitations": [
            "This lab has no TRACE API; internal transactions and block rewards are not indexed.",
            "The Besu node is not an archive node. Historical state needed by some contract/token metadata fetchers may be unavailable.",
            "Noto token privacy and transfer semantics mean public ERC-20 catalogs can be incomplete even when block/transaction indexing works.",
            "Pente private state and Agora payment/evidence records are not part of this public-EVM explorer.",
        ],
    }
    if args.transaction_hash:
        transaction = optional_json(base + f"/api/v2/transactions/{args.transaction_hash}")
        data = transaction.get("data")
        summary = None
        if isinstance(data, dict):
            summary = {
                "status": data.get("status"),
                "result": data.get("result"),
                "block_number": data.get("block_number"),
                "timestamp": data.get("timestamp"),
                "method": data.get("method"),
                "transaction_types": data.get("transaction_types"),
                "to": (data.get("to") or {}).get("hash"),
            }
        report["transaction"] = {
            "hash": args.transaction_hash,
            "http_status": transaction["http_status"],
            "found": transaction["http_status"] == 200,
            "summary": summary,
        }
    if args.contract_address:
        contract = optional_json(base + f"/api/v2/addresses/{args.contract_address}")
        data = contract.get("data")
        summary = None
        if isinstance(data, dict):
            summary = {
                "is_contract": data.get("is_contract"),
                "is_verified": data.get("is_verified"),
                "has_logs": data.get("has_logs"),
                "has_tokens": data.get("has_tokens"),
                "has_token_transfers": data.get("has_token_transfers"),
                "creation_status": data.get("creation_status"),
            }
        report["contract"] = {
            "address": args.contract_address,
            "http_status": contract["http_status"],
            "found": contract["http_status"] == 200,
            "summary": summary,
        }
    if args.token_address:
        token = optional_json(base + f"/api/v2/tokens/{args.token_address}")
        data = token.get("data")
        report["token"] = {
            "address": args.token_address,
            "http_status": token["http_status"],
            "found": token["http_status"] == 200,
            "message": data.get("message") if isinstance(data, dict) else None,
        }

    output = Path(args.output)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    healthy = health.get("healthy") is True
    ui_ok = ui_status == 200 and "Blockscout" in ui_html
    indexed = latest_indexed is not None and chain_head is not None and latest_indexed > 0
    return 0 if healthy and ui_ok and indexed else 1


if __name__ == "__main__":
    raise SystemExit(main())
