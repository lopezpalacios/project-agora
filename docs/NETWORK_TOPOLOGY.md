# Network topology and architecture A/B analysis

**Status:** a three-node shared-ledger topology was installed and verified locally. Architecture A (one shared ledger) is implemented for the real path. Architecture B (multiple ledgers) exists only as a simulated message-envelope harness and is not connected to the payment orchestrator.

## The two architectures

| Dimension | Architecture A — single shared ledger | Architecture B — separate ledgers per booking centre or jurisdiction |
| --- | --- | --- |
| Atomic token legs | **Possible**; both Noto unlocks are in one Atom call on the shared EVM ledger | **Not directly atomic**; the two ledgers cannot participate in one EVM transaction |
| Cross-currency PvP | Implemented with official Noto Atom flow | Requires a cross-ledger protocol (HTLC, escrow, trusted coordinator, or linked settlement service) |
| Legal liability boundary | Each issuer still owns its token contract and deposit liability; network is shared | Liability and network boundaries can align more closely |
| Privacy | Pente privacy groups can keep selected approval data private; EAS evidence may be public or private depending on deployment | Potentially stronger jurisdictional/data-sovereignty separation |
| Operational complexity | Lower; one chain, shared finality view | Higher; multiple chain lifecycles, bridges, counters, reconciliation |
| Failure modes | One network outage affects all connected centres | A ledger outage affects only its own; cross-ledger settlement can get stuck |
| Legal finality | Still a policy/legal question; chain atomicity is not legal discharge | Even harder; a cross-ledger protocol must define failure, recovery and legal consequences |
| Evidence | EAS on the same chain gives a coherent transaction/evidence ordering | Evidence must be bridged or duplicated across networks |
| Recommended first PoC | **Selected** | Proposed for later jurisdictional separation |

### Why Architecture A was chosen

1. The requirement is best met by a real, testable atomic PvP. With the shared ledger, the official Paladin `Atom` primitive provides this without inventing a custom bridge or custody contract.
2. Evidence (EAS) and token operations can be observed on the same ledger and checked consistently.
3. The PoC can demonstrate the complete flow with one devnet, which is feasible in a local environment.
4. Legal-issuer and booking-centre separations remain policy and accounting boundaries; a shared ledger does not merge their liabilities.

### Why Architecture B is still relevant

Separate ledgers may be required by jurisdiction, data residency, supervisory access, independent governance, or commercial confidentiality. The cross-network harness in [agora/cross_network.py](../agora/cross_network.py) models an envelope and receipt exchange between networks. It implements message signatures, source transaction proofs, nonce replay protection, deadline checks, idempotent inbox handling and receipts. It **does not** move tokens, lock collateral, prove atomic cross-ledger settlement or integrate with the payment saga. Any statement that cross-network settlement is atomic would be false in this repository.

For Architecture B, a future design would need to choose and formally specify one of: an escrow/collateral model, an HTLC-style conditional transfer, a regulated payment system or RTGS integration, a trusted settlement agent, or a combination. Each has different legal and operational finality. None is built here.

## Verified local topology

```mermaid
flowchart TB
    subgraph K8S["OrbStack Kubernetes — paladin namespace"]
        B1["Besu node1"]
        B2["Besu node2"]
        B3["Besu node3"]
        P1["Paladin node1<br/>local devnet"]
        P2["Paladin node2<br/>local devnet"]
        P3["Paladin node3<br/>local devnet"]
        P1 --- B1
        P2 --- B2
        P3 --- B3
        OP["paladin-operator<br/>(scaled to 0 after bootstrap)"]
        SCD["System contracts:<br/>Noto, Pente, Atom, registry, factories"]
        REG["Node registrations<br/>node1/node2/node3"]
        B1 --- SCD
    end
    API["Agora control plane<br/>SQLite + FastAPI"] --> BR["Node chain bridge<br/>localhost:31900"]
    BR --> P1
    BR --> P2
    BR --> P3
    BR --> B1
    subgraph IDS["Logical identities"]
        I1["eurNotary@node1<br/>usdNotary@node2<br/>chfNotary@node3"]
        I2["eurCompliance@node1<br/>usdCompliance@node2"]
        I3["orchestrator@node3<br/>CORP-A/B/C/D/FX-LP/FUND-AM@node3"]
    end
    IDS -.-> P1
    IDS -.-> P2
    IDS -.-> P3
```

- **Chain:** Besu 25.8.0, three nodes, devnet consensus used by the Paladin Helm chart.
- **Paladin:** v1.0.0, chart/operator 1.0.0, PostgreSQL 17.6 per node.
- **Ports on the local host:** Besu 31545/31645/31745; Paladin 31548/31648/31748; bridge 31900; optional Blockscout nginx 4000 (loopback only).
- **System contracts:** 30 smart-contract deployments reached `Success`; three node registrations were published.
- **Noto:** one token per legal issuer; real addresses are recorded in [evidence/real-chain-verification.json](../evidence/real-chain-verification.json).
- **Atom:** the official `AtomFactory`/`Atom` artifacts copied from Paladin v1.0.0 are used for PvP.
- **Pente:** the approval registry is deployed inside a privacy group with members on node1 and node2; a node3 outsider read is denied with `PD012502`.
- **EAS:** EAS 1.4.0 and SchemaRegistry deployed from vendored pinned artifacts; six Agora schemas registered; real attest/verify/revoke/expiry checks recorded.
- **Operator:** paused after bootstrap because of the probe issue described below. The chain remains operational; lifecycle management by the operator is disabled in this local lab.

### Live topology view

The `/platform` browser view turns this configuration into a live logical map. In real mode the bridge exposes `GET /network/status`, which checks an allow-list of nodes with Besu JSON-RPC `eth_chainId` and `eth_blockNumber`. The default allow-list is `node1,node2,node3`. These checks prove that the HTTP RPC path is answering; they are not consensus-health, disk, memory, mempool or Prometheus telemetry. The map also reports token addresses/supplies from bridge state, EAS contract addresses/schemas, the Pente group count, participants, accounts and reconciliation state.

The explorer and platform map are read-only views over the control plane and bridge. They do not add a separate index, change the topology or claim the unverified node4 path. See [EXPLORER.md](EXPLORER.md).

### Local identity co-location limitation

The first four-node kind attempt was unstable on the local 8 GB environment: image loading and control-plane/API availability failed. A four-node OrbStack Kubernetes attempt also failed because the upstream operator hard-coded a one-second JVM liveness timeout (`sh -c pidof java`) and the Besu/Paladin pods restarted under load. The working local topology is **three Paladin nodes and three Besu nodes**. Corporate, fund and orchestrator identities are co-located on **node3**.

This means the local verification does **not** prove independent corporate network administration, separate corporate databases, or a corporate identity isolated from node3. The requirement for a separate fourth corporate environment is **UNVERIFIED**. It is not silently claimed. A four-node or multi-cluster deployment remains future work.

The local script [scripts/deploy/local-orbstack-up.sh](../scripts/deploy/local-orbstack-up.sh) pauses the operator after contracts deploy and patches tolerant probes. The probe workaround is specific to the local lab; it must not be copied into a production design without understanding the upstream operator's lifecycle and resource requirements.

## Private approval topology (Pente)

The synthetic compliance model uses a deterministic local rule set. Separately, to demonstrate privacy-preserving inter-bank approvals, the bridge can create a Pente privacy group for two compliance members and deploy a small `PrivateApprovalRegistry` contract. In the recorded run:

- group members: `eurCompliance@node1`, `usdCompliance@node2`;
- privacy group address: recorded in [evidence/real-adapters-smoke.json](../evidence/real-adapters-smoke.json);
- an approval was submitted by node1 and read by node2 (`approved: true`);
- an outsider on node3 received `PD012502: Privacy group ... not found` when attempting to read.

Pente is not used for the main payment ledger itself; it is a privacy/approval demonstration. Real compliance policy, regulatory reporting and legal review would need a much stronger design.

## Evidence topology (EAS)

EAS schema registration and attestations occur on the shared Besu ledger from the chain bridge. The control plane records attestation UIDs and transaction hashes. EAS verification checks:

- existence and decoded fields;
- revocation time;
- expiration time;
- schema/ref metadata where applicable.

EAS `isAttestationValid` by itself only checks existence, so the bridge and Python store enforce revocation and expiry checks as well. Public EAS data contains hashed transaction references rather than raw synthetic identifiers. This does not make public EAS suitable for confidential production data without a privacy design.

### Optional public block explorer

The same local Besu chain can optionally be indexed by Blockscout. Because the Besu node has no TRACE API and is not an archive node, the committed stack runs Blockscout in reduced mode (no internal transactions, block rewards, pending transactions or archival balances). It indexes public EVM state only; Pente private state and Agora's control-plane records are outside its view. It is a diagnostic block explorer, not the system of record. See [BLOCKSCOUT.md](BLOCKSCOUT.md).

## Cross-network harness

The implemented harness is deliberately narrow:

```text
message → signature check → nonce check → deadline check → source proof check
        → idempotent inbox insert → optional source-network verification → receipt
```

It is used only in its own tests. It is not wired into `PaymentOrchestrator`, does not move Noto tokens across networks, and does not settle FX. It is an analysis tool for the message and replay semantics that a future Architecture B design would need.

## Proposed staging topology (not applied)

The Terraform/Ansible blueprint adds:

- a DigitalOcean VPC with no public admin-RPC ports;
- one persistent Headscale droplet (Terraform `prevent_destroy` and backups/monitoring disabled for cost);
- ephemeral participant droplets for EUR-BC, USD-BC, CHF-BC and corporate treasury;
- Headscale for private coordination, with Tailscale clients on participants;
- an Ansible playbook for Docker, Headscale and Tailnet joining.

It is **PROPOSED/UNVERIFIED**, costs money if applied, creates no resources with default variable values, and is never applied by CI on a pull request. See [INFRASTRUCTURE.md](INFRASTRUCTURE.md). A real deployment would also need to replace the local bridge authentication assumptions with production PKI, secrets management, monitoring and backups, and would need a separate analysis for the fourth corporate node.
