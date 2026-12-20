# Architecture

**Status:** implemented and tested for the local proof of concept. The bank ledger, compliance policy, fund unit ledger, FX prices and all external participants are synthetic. The chain-side Noto, Pente, Atom PvP and EAS components are real software running in a local lab.

## Design in one paragraph

Project Agorá is implemented as a **modular monolith** with explicit service boundaries and replaceable adapters. The control plane owns payment state, booking-centre accounting, reconciliation and API/CLI access. Token movement and attestations are delegated to a token-evidence adapter layer. In the default mode both adapters are deterministic simulations. In real mode a local Node bridge talks to Paladin Noto/Pente and EAS on a Besu devnet. The same payment saga, ledger and reconciliation code is used in both modes.

## Context and components

```mermaid
flowchart LR
    ISO["ISO 20022 pain/pacs/camt"] --> API["FastAPI control plane"]
    UI["Dashboard, explorer and platform shells"] --> API
    CLI["Agora CLI / demo"] --> SVC
    API --> SVC["Payment, deposit, FX, fund, treasury, reconciliation services"]

    SVC --> STORE[(SQLite control-plane store)]
    SVC --> BANK["Bank ledger service<br/>legal-issuer journals"]
    SVC --> COMP["Synthetic compliance"]
    SVC --> ORACLE["Signed synthetic oracle"]
    SVC --> FIN["Finality service"]

    SVC --> TADAPT{"Token adapter"}
    TADAPT -->|simulated| SIM["Simulated Noto"]
    TADAPT -->|real| BRIDGE["Node chain bridge"]
    BRIDGE --> NOTO["Paladin Noto"]
    BRIDGE --> PENTE["Paladin Pente"]
    BRIDGE --> ATOM["Official Paladin Atom PvP"]

    SVC --> EADAPT{"Evidence adapter"}
    EADAPT -->|local| EHASH["Deterministic local evidence"]
    EADAPT -->|real| BRIDGE
    BRIDGE --> EAS["EAS v1.4.0 on Besu"]
    BRIDGE --> BESU["Besu JSON-RPC"]
    NOTO --> BESU
    PENTE --> BESU
```

The Python package is deliberately small and readable:

| Module | Responsibility |
| --- | --- |
| [agora/models.py](../agora/models.py) | Domain models, including payments, accounts, legal issuers, booking confirmations, FX quotes, attestations, fund units and treasury objects |
| [agora/money.py](../agora/money.py) | Exact currency and minor-unit arithmetic; no floating-point money |
| [agora/planning.py](../agora/planning.py) | Resolves the participant, account, legal issuer and payment flow for an instruction |
| [agora/payments.py](../agora/payments.py) | Payment saga and state machine, including same-currency and FX paths |
| [agora/deposits.py](../agora/deposits.py) | Issuance and redemption of deposits at a legal issuer |
| [agora/ledger.py](../agora/ledger.py) | Per-legal-issuer deposit journals, booking confirmations and balance derivation |
| [agora/finality.py](../agora/finality.py) | Booking-centre finality and separation of finality layers |
| [agora/compliance.py](../agora/compliance.py) | Deterministic synthetic compliance checks and manual deny overrides |
| [agora/evidence.py](../agora/evidence.py) | EAS schema loading, attestation chaining and verification facade |
| [agora/fx.py](../agora/fx.py) | FX quote creation, expiry, acceptance, fees and LP legs |
| [agora/oracle.py](../agora/oracle.py) | Ed25519-signed synthetic reference rates, market data and NAV observations |
| [agora/reconciliation.py](../agora/reconciliation.py) | Noto supply versus bank liabilities, journals, confirmations, evidence and ISO records |
| [agora/iso20022.py](../agora/iso20022.py) | Official-XSD validation, canonicalisation and ISO lifecycle records |
| [agora/fund.py](../agora/fund.py) | Internal MMF-style unit ledger and cash transfer coordination |
| [agora/treasury.py](../agora/treasury.py) | Forecasts, policies, reserves and investment capacity |
| [agora/cross_network.py](../agora/cross_network.py) | Signed cross-network message-envelope harness |
| [agora/api.py](../agora/api.py) | HTTP API |
| [agora/dashboard.py](../agora/dashboard.py) | Read-only dashboard shell and authenticated snapshot |
| [agora/explorer.py](../agora/explorer.py) | Read-only cross-record search, payment/evidence/token/ISO detail and live topology assembly |
| [agora/explorer_ui.py](../agora/explorer_ui.py), [agora/platform_ui.py](../agora/platform_ui.py) | Vanilla HTML/CSS/JS explorer and topology-map shells; shared helpers in [agora/ui_shared.py](../agora/ui_shared.py) and [agora/webui.py](../agora/webui.py) |
| [agora/cli.py](../agora/cli.py) | Operator CLI and synthetic demo |

## Payment saga

```mermaid
sequenceDiagram
    participant C as Corporate / API caller
    participant P as Payment service
    participant K as Compliance
    participant E as Evidence
    participant F as FX
    participant T as Token adapter
    participant B as Bank ledger
    participant N as Finality

    C->>P: payment instruction
    P->>P: validate accounts, legal issuer, currency, amount
    P->>K: synthetic policy checks
    K-->>P: approved or rejected
    P->>E: validation, eligibility and compliance attestations
    alt FX
        P->>F: request or accept quote
        F-->>P: executable rate, fees, expiry
        P->>E: quote-acceptance attestation
        P->>T: atomic Noto PvP (lock, prepare, Atom execute)
    else same currency
        P->>T: Noto transfer
    end
    T-->>P: token receipts and transaction hashes
    P->>B: debit/credit deposit journals
    B-->>P: booking confirmations
    P->>N: booking-centre finality
    N-->>P: FINAL or pending manual review
    P->>E: settlement and final evidence
    P->>P: state SETTLED, reconciliation hook
```

The persisted payment states are:

`RECEIVED → VALIDATED → COMPLIANCE_APPROVED → EVIDENCE_ATTESTED → AWAITING_QUOTE → QUOTE_ACCEPTED → RESERVED → TOKEN_CONFIRMED → BOOKED → SETTLED`

Failure paths end in `REJECTED`, `FAILED` or `CANCELLED`. Not every flow traverses every state; the orchestrator only advances through the applicable steps.

### Atomicity boundaries

1. **Noto/Atom PvP on the shared ledger** is atomic in the EVM-transaction sense. The two Noto unlock legs execute in one Atom call or neither does. On a failed prepare, abort, delegate or execute path, the token layer reports a failure before either leg is final. The test suite explicitly checks that a failure leaves no one-sided token finality and that the PvP handle is aborted or failed.
2. **Bank accounting and token movement are not one transaction.** The token transaction and the SQLite journal write are distinct systems. The saga records token receipts, performs deterministic accounting, and reconciliation detects divergence. A crash between those steps is an operational recovery problem, not hidden atomicity.
3. **Booking-centre finality is policy, not consensus.** The finality service applies configured auto/manual rules and records the resulting state. It is a synthetic institutional control.
4. **Legal discharge is not implemented.** Nothing in the code or evidence should be read as discharging a real payment obligation.

For a detailed treatment see [SETTLEMENT_FINALITY.md](SETTLEMENT_FINALITY.md).

## Identity and authorisation model

- Participants and legal issuers are separate: a participant can act for one booking centre, while a legal issuer owns the Noto token contract and deposit liability.
- API tokens are generated by an explicit CLI, stored only as hashes, and carry roles. Mutation endpoints require an explicit permission.
- The real chain bridge uses Paladin identities such as `eurNotary@node1` and `orchestrator@node3`. These are **local devnet identities**, not production keys.
- EAS evidence transactions are attested by configured identities. The stored public `transactionId` field is a SHA-256 digest of the synthetic transaction reference, not the raw reference.
- The local chain bridge can require a shared bearer token with `AGORA_BRIDGE_TOKEN`, but the Kubernetes NodePort lab is a developer environment without production mTLS or key management.

## Chain bridge design

The Node/TypeScript bridge in [integrations/chain-bridge](../integrations/chain-bridge) is the only component that talks to Paladin, Besu and EAS. It recognises:

- Paladin domains: Noto, Pente and the system Atom/AtomFactory.
- Noto operations: deploy per issuer, mint, transfer, burn, balance and receipt-derived supply.
- PvP: official Paladin `Atom`/`AtomFactory` sequence with lock, prepare, delegate and execute.
- EAS: deploy EAS/SchemaRegistry, register the six Agora schemas, attest, verify and revoke.
- Pente: create a privacy group, deploy the Agora approval registry in it, approve and read.

The bridge returns transaction IDs and hashes to the Python control plane. Its state file records issuer token addresses, EAS addresses, schema UIDs, PvP handles and Pente groups. Restarting the bridge reloads that state, but Pente group handles are held in an in-memory map; this is a known limitation (see [RISKS.md](RISKS.md)).

The EAS contract ABIs and bytecode are vendored under `integrations/chain-bridge/artifacts` from pinned EAS package 1.9.0. This keeps the runtime bridge image limited to the Paladin SDK, ethers and axios, and removes the EAS build toolchain from the production dependency audit. Solidity compiler tooling for regenerating artifacts is deliberately installed only on request.

## Read-only explorer and topology

The explorer and platform map do not own a second index or database. They are read-only facades over the same services, store and adapters:

- The HTML shells at `/explorer` and `/platform` contain no data. Every JSON request carries the operator's local bearer token.
- Explorer endpoints require `audit.read` or `reconciliation.run`. Search fans out across the control-plane tables and returns bounded, grouped results; detail views reuse payment events, evidence records, token operations, booking confirmations, journals and reconciliation runs.
- Evidence detail performs live backend verification through the configured evidence adapter. Real EAS verification goes through the chain bridge, so its revocation/expiry handling applies.
- The topology snapshot pulls control-plane state plus bridge-reported token/EAS metadata, chain-bridge health and a node check. The node check calls Besu JSON-RPC `eth_chainId` and `eth_blockNumber` for an allow-list (default `node1,node2,node3`); it is a reachability probe, not consensus or host telemetry.
- The platform UI renders a logical participant/issuer account-relationship graph, with a selectable detail panel and an always-visible accessible account table. It polls every 20 seconds; it is not a subscription or streaming service.
- Pente private state is not surfaced by the public topology view. Transaction/address links to an optional Blockscout instance are enabled only by `AGORA_BLOCKSCOUT_URL`; Blockscout is a public-EVM inspection aid and not the payment system of record.

The read views do not mutate chain or control-plane state. The only write in the verification script is an API token issued into a temporary copy of the local database. See [EXPLORER.md](EXPLORER.md) and [BLOCKSCOUT.md](BLOCKSCOUT.md).

## Storage model

SQLite is used for the local control plane because it keeps the PoC small, inspectable and deterministic. It is **not** a production banking database. Tables cover:

- reference data (`participants`, `legal_issuers`, `accounts`, `actors`, `api_tokens`);
- idempotency and audit (`idempotency`, `audit_log`);
- payments and events (`payments`, `payment_events`);
- token operations, balances, supply and locks;
- bank journals and booking confirmations;
- FX quotes;
- EAS attestations and schema UIDs;
- compliance overrides;
- fund positions and events;
- oracle observations;
- ISO messages and correlations;
- reconciliation runs and findings;
- treasury forecasts and policies.

Journal and token-operation IDs are deterministic for a payment/leg/activity, which lets retries and reconciliation recognise duplicates. Schema migrations are additive and idempotent for the PoC.

## Design choices and limits

- **Modular monolith over microservices.** The system is easier to audit and run on a laptop, while services and adapters remain separable.
- **One shared ledger for the real path.** This is the only topology in which Noto/Atom PvP is actually atomic. Separate booking-centre ledgers require a different settlement mechanism and are not claimed as implemented.
- **Evidence is an attestation of process, not a consensus layer.** EAS records are not used to move money and cannot create bank finality.
- **Simulated default adapters.** The test suite is deterministic and offline; real-chain checks are separate, expensive verification runs with recorded evidence.
- **No production IAM, KMS, HSM, monitoring or backup.** Those are identified as production work in [SECURITY.md](SECURITY.md) and [RISKS.md](RISKS.md).
