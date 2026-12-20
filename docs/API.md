# API guide

The FastAPI control plane is started with `.venv/bin/python -m agora.cli serve`. Its live OpenAPI document is at `http://127.0.0.1:8000/docs`. The API is a local synthetic PoC; do not expose it on an untrusted network.

## Authentication

Create a local bearer token:

```bash
.venv/bin/python -m agora.cli token issue ACT-CORP-A
```

Send it as `Authorization: Bearer <token>`. Tokens are stored only as hashes. Role checks are enforced in the service layer. `GET /health`, `GET /`, and the HTML shells `GET /dashboard`, `GET /explorer` and `GET /platform` are public; almost everything else requires a token. The HTML shells contain no account, payment, chain or evidence data.

## Endpoint groups

| Group | Endpoints (prefix) |
| --- | --- |
| Health/identity | `GET /health`, `GET /`, `GET /actors/me` |
| Reference data | `GET /registry/participants`, `/registry/legal-issuers`, `/registry/accounts` |
| Deposits | `POST /deposits/issue`, `/deposits/redeem`, `/deposits/finalize` |
| Payments | `POST/GET /payments`; `GET /payments/{payment_id}`; events, confirmations, evidence; `POST /payments/{payment_id}/quotes/{quote_id}/accept`; `POST /payments/{payment_id}/finalize` |
| FX quotes | `POST /fx/quotes`; `GET /fx/quotes/{quote_id}` |
| Reconciliation | `POST/GET /reconciliation/runs`; `GET /reconciliation/runs/{run_id}` |
| Oracle | `GET /oracle/rates`, `/oracle/market-data`, `/oracle/public-key` |
| Evidence | `POST /evidence/verify`, `/evidence/revoke`; `GET /evidence/{uid}` |
| Funds | `GET /funds`, `/funds/{fund_id}/nav`, positions and events; `POST /funds/{fund_id}/subscriptions`, `/redemptions`; `GET /funds/reconciliation/units` |
| Treasury | `GET /treasury/{participant_id}/snapshot`; forecasts, close and policies |
| ISO 20022 | `POST/GET /iso20022/messages`; `GET /iso20022/messages/{record_id}`, lifecycle; correlation lookup |
| Dashboard | `GET /dashboard` (shell), `GET /dashboard/data` (requires audit/reconciliation role) |
| Explorer and topology | `GET /explorer` (shell), `/platform` (shell), `/explorer/search`, `/explorer/payments/{payment_id}`, `/explorer/evidence/{uid}`, `/explorer/token-operations/{operation_id}`, `/explorer/iso/{record_id}`, `/platform/topology`; JSON endpoints require audit/reconciliation role |

## Explorer and topology

The browser views are at `/explorer` and `/platform`. Their JSON endpoints are read-only and require `audit.read` or `reconciliation.run`:

```bash
AUDITOR=$(.venv/bin/python -m agora.cli token issue ACT-AUDITOR)
curl -sS -H "Authorization: Bearer $AUDITOR" \
  "http://127.0.0.1:8000/explorer/search?q=TXN-API-1&limit=25"
curl -sS -H "Authorization: Bearer $AUDITOR" \
  "http://127.0.0.1:8000/platform/topology"
```

- Search is grouped into payments, attestations, token operations, ISO messages, accounts and legal issuers. Queries must be at least two characters.
- Payment detail aggregates events, evidence, token operations, quote/PvP, confirmations, journals and reconciliation.
- Evidence detail performs live backend verification; a failed verification is returned as an error/unknown result rather than masked.
- Topology combines control-plane state with bridge-reported token/EAS metadata and bridge node checks. Node checks are JSON-RPC reachability probes, not consensus-health telemetry.
- Set `AGORA_BLOCKSCOUT_URL` to turn transaction/address hashes into external links. Blockscout is optional and does not replace the Agora audit views.

See [EXPLORER.md](EXPLORER.md) and [BLOCKSCOUT.md](BLOCKSCOUT.md) for roles, UI behaviour, command examples and limits.

## Example: issue a deposit

The calling actor must belong to the issuing booking centre and hold the relevant issuance permission.

```bash
TOKEN=$(.venv/bin/python -m agora.cli token issue ACT-EUR-OPS)
curl -sS -X POST http://127.0.0.1:8000/deposits/issue \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-deposit-1' \
  -d '{"issuer_id":"LE-EUR-BC","account_id":"ACC-CORP-A-EUR","amount":"100000.00","reference":"synthetic funding"}'
```

## Example: same-currency payment

```bash
TOKEN=$(.venv/bin/python -m agora.cli token issue ACT-CORP-A)
curl -sS -X POST http://127.0.0.1:8000/payments \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: demo-payment-1' \
  -d '{
    "transaction_id":"TXN-API-1",
    "originating_corporate":"CORP-A",
    "originating_legal_entity":"LE-CORP-A",
    "source_currency":"EUR",
    "source_amount":"100000.00",
    "beneficiary_corporate":"CORP-D",
    "beneficiary_legal_entity":"LE-CORP-D",
    "delivery_currency":"EUR",
    "conversion_preference":"ORIGINAL_CURRENCY",
    "payment_reference":"API INVOICE"
  }'
```

The test `test_deposit_and_same_currency_payment_via_api` covers this flow, including idempotent retry and payment visibility restrictions.

## FX flow

1. `POST /payments` with different source and delivery currencies and `conversion_preference: "CONVERT"` returns an `AWAITING_QUOTE` payment and a quote.
2. `POST /payments/{payment_id}/quotes/{quote_id}/accept` executes the PvP token legs and booking. With the real adapter it uses Noto/Atom; with the simulated adapter it uses lock/commit semantics.
3. A quote can be accepted once and cannot be accepted after expiry. The quote's `executable_rate` and the payment's delivery amount are recorded.

## ISO 20022 ingestion

`POST /iso20022/messages` accepts `{"xml":"<Document ...>", "direction":"INBOUND", "expected_type": null}`. It returns validation details, a record ID and a correlation ID. Ingestion requires an actor with ISO access. A malformed, wrong-namespace, DOCTYPE/XXE, XSD-invalid or business-invalid message is rejected/recorded according to the gateway lifecycle; it is not coerced into a valid payment.

## Errors and limits

- Errors use structured `{"error": {"code", "message", "details"}}` bodies.
- Unknown or revoked tokens return 401/403; unknown resources return 404; business conflicts return 409.
- Explorer queries shorter than two characters fail validation (HTTP 422 with `VALIDATION_ERROR`).
- The API is local-only by default. The container's explicit `--allow-non-loopback` flag is for a private container network, not public exposure.
- There is no production rate limiting, API-key expiry/rotation, mTLS or customer data protection. See [SECURITY.md](SECURITY.md).
