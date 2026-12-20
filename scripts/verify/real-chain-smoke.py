#!/usr/bin/env python3
"""End-to-end verification against the real local Paladin v1.0.0 + EAS devnet.

This script requires:
  * the local chain bridge on 127.0.0.1:31900,
  * a running four-node Paladin devnet at ports 31545-31850,
  * a FRESH chain (no prior Noto balances) and a new SQLite database.

It deliberately exercises real Noto issuance, real EAS attestations and, if the
FX phase succeeds, a real atomic Noto PvP built with Paladin's Atom contract.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(ROOT / "network" / ".runtime" / "real-chain-agora.db"))
    parser.add_argument("--output", default=str(ROOT / "evidence" / "real-chain-verification.json"))
    parser.add_argument("--allow-existing-supply", action="store_true")
    args = parser.parse_args()

    os.environ["AGORA_TOKEN_ADAPTER"] = "paladin"
    os.environ["AGORA_EVIDENCE_BACKEND"] = "eas"
    os.environ.setdefault("AGORA_BRIDGE_URL", "http://127.0.0.1:31900")

    from agora.app import create_app
    from agora.models import PaymentInstruction

    db_path = Path(args.db)
    existed = db_path.exists()
    app = create_app(db_path=db_path, oracle_key_path=db_path.parent / "oracle_ed25519.pem")
    try:
        if getattr(app.tokens, "name", None) != "paladin-noto":
            raise SystemExit("real-chain smoke requires AGORA_TOKEN_ADAPTER=paladin")
        if app.evidence.mode != "EAS_ONCHAIN":
            raise SystemExit("real-chain smoke requires AGORA_EVIDENCE_BACKEND=eas")
        bridge = app.tokens.bridge
        token_addresses = app.tokens.ensure_all_tokens()
        supplies = {i.id: app.tokens.supply(i.id) for i in app.store.list_legal_issuers()}
        if not existed and any(v > 0 for v in supplies.values()) and not args.allow_existing_supply:
            raise SystemExit(
                "the Noto tokens already have supply but the SQLite ledger is new; "
                "reset the local devnet or pass --allow-existing-supply with a matching ledger"
            )
        eas_setup = app.evidence.register_schemas()

        def issue(actor, issuer, account, amount, ref):
            return app.deposits.issue(
                actor_id=actor,
                issuer_id=issuer,
                account_id=account,
                amount_minor=amount,
                reference=ref,
                idempotency_key=f"real-fund-{issuer}-{account}-{amount}",
            )

        issuances = {
            "A_EUR": issue("ACT-EUR-OPS", "LE-EUR-BC", "ACC-CORP-A-EUR", 100_000_00, "REAL TEST FUND A EUR"),
            "B_USD": issue("ACT-USD-OPS", "LE-USD-BC", "ACC-CORP-B-USD", 100_000_00, "REAL TEST FUND B USD"),
            "C_CHF": issue("ACT-CHF-OPS", "LE-CHF-BC", "ACC-CORP-C-CHF", 100_000_00, "REAL TEST FUND C CHF"),
            "LP_USD": issue("ACT-USD-OPS", "LE-USD-BC", "ACC-FX-LP-USD", 200_000_00, "REAL TEST LP USD"),
            "LP_CHF": issue("ACT-CHF-OPS", "LE-CHF-BC", "ACC-FX-LP-CHF", 200_000_00, "REAL TEST LP CHF"),
        }

        same = app.payments.submit(
            PaymentInstruction(
                transaction_id="REAL-SAME-CCY-1",
                originating_corporate="CORP-A",
                originating_legal_entity="LE-CORP-A",
                source_currency="EUR",
                source_amount=Decimal("10000.00"),
                beneficiary_corporate="CORP-D",
                beneficiary_legal_entity="LE-CORP-D",
                delivery_currency="EUR",
                conversion_preference="ORIGINAL_CURRENCY",
                payment_reference="REAL TEST SAME CURRENCY",
            ),
            "ACT-CORP-A",
            idempotency_key="real-same-ccy-1",
        )
        if same.payment.state.value != "SETTLED":
            raise SystemExit(
                f"same-currency payment failed: {same.payment.state.value} {same.payment.rejection_reason}"
            )

        def run_fx(transaction_id: str, originator: str, beneficiary: str, source: str, target: str):
            submitted = app.payments.submit(
                PaymentInstruction(
                    transaction_id=transaction_id,
                    originating_corporate=originator,
                    originating_legal_entity=f"LE-{originator}",
                    source_currency=source,
                    source_amount=Decimal("10000.00"),
                    beneficiary_corporate=beneficiary,
                    beneficiary_legal_entity=f"LE-{beneficiary}",
                    delivery_currency=target,
                    conversion_preference="CONVERT",
                    payment_reference=f"REAL TEST FX {source}->{target}",
                ),
                f"ACT-{originator}",
                idempotency_key=f"real-{transaction_id}-submit",
            )
            if submitted.payment.state.value != "AWAITING_QUOTE" or submitted.quote is None:
                raise SystemExit(
                    f"FX submit failed: {submitted.payment.state.value} {submitted.payment.rejection_reason}"
                )
            accepted = app.payments.accept_quote(
                submitted.payment.id,
                submitted.quote.id,
                f"ACT-{originator}",
                idempotency_key=f"real-{transaction_id}-accept",
            )
            if accepted.payment.state.value != "SETTLED":
                raise SystemExit(
                    f"FX accept failed: {accepted.payment.state.value} {accepted.payment.rejection_reason}"
                )
            return submitted, accepted

        eur_usd = run_fx("REAL-FX-EUR-USD-1", "CORP-A", "CORP-B", "EUR", "USD")
        usd_chf = run_fx("REAL-FX-USD-CHF-1", "CORP-B", "CORP-C", "USD", "CHF")

        reconciliation = app.reconciliation.run_full("ACT-AUDITOR")
        bridge_health = bridge.get("/health")
        eas_status = bridge.get("/eas/status")

        def payment_summary(payment):
            return {
                "payment_id": payment.id,
                "transaction_id": payment.transaction_id,
                "flow": payment.flow.value,
                "state": payment.state.value,
                "source_amount_minor": payment.source_amount_minor,
                "delivery_amount_minor": payment.delivery_amount_minor,
                "token_txs": [
                    receipt.get("external_ref") for receipt in payment.metadata.get("token_receipts", [])
                ],
                "evidence": [
                    {"schema": item["schema"], "uid": item["uid"], "tx_hash": item.get("tx_hash")}
                    for item in payment.metadata.get("evidence_chain", [])
                ],
                "confirmations": [
                    {
                        "leg_id": c.leg_id,
                        "status": c.settlement_status.value,
                        "reference": c.booking_reference,
                        "evidence_reference": c.evidence_reference,
                    }
                    for c in app.store.get_confirmations(payment.transaction_id)
                ],
            }

        summary = {
            "verified_at": datetime.now(UTC).isoformat(),
            "environment": "local-paladin-v1.0.0-eas-v1.4.0",
            "note": "Synthetic PoC. Real local chain, synthetic funds and synthetic legal entities.",
            "token_adapter": app.tokens.name,
            "evidence_backend": app.evidence.mode,
            "bridge_health": bridge_health,
            "tokens": token_addresses,
            "eas": {
                "schema_registry": eas_status.get("schema_registry"),
                "eas": eas_status.get("eas"),
                "schemas": eas_status.get("schemas"),
                "setup": eas_setup,
            },
            "issuances": {k: v["transaction_id"] for k, v in issuances.items()},
            "same_currency_payment": payment_summary(same.payment),
            "fx_payments": {
                "EUR_USD": payment_summary(eur_usd[1].payment),
                "USD_CHF": payment_summary(usd_chf[1].payment),
            },
            "reconciliation": {
                "status": reconciliation["status"],
                "run_id": reconciliation["id"],
                "finding_count": reconciliation["finding_count"],
                "findings": reconciliation["findings"],
            },
        }
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
        print(json.dumps(summary, indent=2, sort_keys=True))
        if reconciliation["status"] != "MATCHED":
            return 2
        return 0
    finally:
        app.close()


if __name__ == "__main__":
    raise SystemExit(main())
