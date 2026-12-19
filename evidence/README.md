# Evidence index

All evidence is from a synthetic proof-of-concept environment. It contains no real customer data, real funds, production credentials or customer identifiers. Addresses, transaction IDs and legal-entity names are synthetic/local devnet artifacts.

## Files

| File | What it proves |
| --- | --- |
| [test-results.json](test-results.json) | Summary of the 111-test Python suite: 0 failures, 0 errors, 0 skipped |
| [real-chain-verification.json](real-chain-verification.json) | Application end-to-end flow against real Noto, Noto PvP/Atom and EAS on the local Besu devnet |
| [real-chain-smoke-2026-12-19.txt](real-chain-smoke-2026-12-19.txt) | Full stdout from the successful real-chain run |
| [real-adapters-smoke.json](real-adapters-smoke.json) | Real EAS valid/revoked/expired verification and real Pente member/outsider test |
| [real-adapters-smoke-2026-12-19.txt](real-adapters-smoke-2026-12-19.txt) | Full stdout from the successful real-adapter test |
| `runtime/` | Local raw JUnit XML output; ignored by Git |
| `2026-12-19-paladin-three-node-pvp-smoke.log` | Historical local smoke log; ignored by Git if it remains untracked |

## Real-chain run provenance

- **Date:** 2026-12-19 UTC.
- **Environment:** local OrbStack Kubernetes, namespace `paladin`; three Paladin nodes and three Besu nodes.
- **Paladin:** v1.0.0 (chart/operator 1.0.0). **Besu:** 25.8.0. **PostgreSQL:** 17.6.
- **EAS:** 1.4.0, deployed from vendored artifacts derived from `@ethereum-attestation-service/eas-contracts@1.9.0`.
- **System contracts:** 30 deployments reached `Success`; node1/node2/node3 registrations were published before the run.
- **Application:** `AGORA_TOKEN_ADAPTER=paladin`, `AGORA_EVIDENCE_BACKEND=eas`, `AGORA_BRIDGE_URL=http://127.0.0.1:31900`, local SQLite runtime DB. Default simulated oracle; synthetic funding, compliance and market data.
- **Command:** `.venv/bin/python scripts/verify/real-chain-smoke.py`.
- **Result:** one same-currency Noto transfer, two Noto/Atom PvP FX settlements (EUR→USD and USD→CHF), real EAS attestations, and full reconciliation `MATCHED` with zero findings.

Recorded addresses:

- Noto EUR: `0xe4f45f50e9603e8730e8ddd31b2b8be12ea2c637`
- Noto USD: `0x4c1279ccde5fe182735b78c2f6e0d5dd0bc6a7e9`
- Noto CHF: `0x55b602c54f7656df7f20c64cd8da2353ad616d47`
- EAS: `0xf044172996c176ac6a42851c78c74c598d1569f0`
- SchemaRegistry: `0x4a68ed0aa0cbb7c71ee37ddc23508fd3f6b310b2`

The EAS public data `transactionId` values are SHA-256 digests of synthetic raw transaction IDs. The application database stores the raw synthetic IDs for internal use.

## Real-adapter smoke provenance

Command: `.venv/bin/python scripts/verify/real-adapters-smoke.py`.

- EAS attestation `0x92865bf3b72addb3efa7827dd9351b4c18b57927ab5bff2af2709aa2188c6ee9`: valid before revocation, invalid (`revoked`) after revocation.
- A second short-lived attestation was valid before expiry and invalid (`expired`) after real wall-clock time advanced.
- Pente privacy group `0xbe8aea5ba538d00bdfaf13fee245eace21d891ba` with approval registry `0x6a8ea1e6ed7d2d83480528716718ec52e5c57f29`; approval tx `0x77b824a76b5666551b5fb2b472974f8db5a3e29568fc458ccccff50639a52a7a`.
- Group member `usdCompliance@node2` read `approved: true`.
- Outsider `outsider@node3` was denied with `PD012502: Privacy group ... not found`.

## What this evidence does not prove

- No production, legal, regulatory, accounting or tax conclusion.
- No independent legal-entity operation: the control-plane SQLite database is shared and corporate identities are co-located on node3 in this lab.
- No cross-network settlement: the message harness was not used in these runs.
- No cloud deployment: no DigitalOcean or Headscale resource was applied.
- No proof that the local lab will stay healthy indefinitely. Upstream hard-coded 1-second probes destabilised the local nodes under resource pressure; the documented local procedure pauses the operator and applies tolerant probes after bootstrap.

Do not publish real customer data, keys or customer identifiers in evidence files. Keep future evidence under the same synthetic rules.
