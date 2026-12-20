# Project Agorá — synthetic tokenised commercial-bank deposit PoC

**Takeaway:** this repository contains a running, testable proof of concept for a shared-ledger, multi-currency institutional deposit network. It combines an independently verified local **Hyperledger Besu + Paladin v1.0.0** devnet with **real Paladin Noto, Pente and official Noto PvP**, plus **real EAS v1.4.0** attestations. The banking ledger, compliance decisions, fund accounting, FX prices, participants and funds are synthetic. It is not a bank, does not connect to real customer accounts, does not move real money and does not establish legal payment finality.

Project Agorá is an independent engineering exercise using public technology. It is not affiliated with the BIS, central banks or any bank participating in the public Project Agorá initiative.

## Verified status

| Capability | Status | Evidence |
| --- | --- | --- |
| Real Noto deposit tokens for EUR/USD/CHF legal issuers | **VERIFIED** on the local chain | `evidence/real-chain-verification.json` |
| Real Noto mint, transfer and supply tracking | **VERIFIED** | Real-chain run and reconciliation `MATCHED` |
| Real atomic Noto PvP (EUR→USD and USD→CHF) | **VERIFIED** | Two FX settlements, `evidence/real-chain-verification.json` |
| Real Pente privacy group and outsider denial | **VERIFIED** | `evidence/real-adapters-smoke.json` |
| Real EAS schema registration, attestation, verification, revocation and expiry | **VERIFIED** | `evidence/real-chain-verification.json`, `evidence/real-adapters-smoke.json` |
| Python test suite | **121 passed, 0 skipped** | `evidence/test-results.json` |
| Explorer and live platform map | **VERIFIED** against the real local chain; browser interaction exercised in headless Chromium | `evidence/explorer-topology-verification.json` |
| Optional local Blockscout explorer | **BUILT + RUNNING**; block/tx index and UI verified; Noto token-catalog metadata incomplete | `evidence/blockscout-verification.json` |
| Local chain bridge | **VERIFIED** against Paladin v1.0.0 | Real-chain evidence |
| ISO 20022 gateway with eight official pinned XSDs | **VERIFIED** parsing/validation tests; business rules synthetic | XSD provenance table and test suite |
| Same-currency and FX payment orchestration | **VERIFIED** with simulated adapters and real chain | Test suite and real-chain evidence |
| Bank ledger, booking centres and finality controls | **SIMULATED** accounting inside the control plane | Test suite |
| Fund units (synthetic MMF/ETF-style service) | **SIMULATED** internal unit ledger, not on-chain | Test suite |
| Treasury forecasting and investment capacity | **SIMULATED** | Test suite |
| Cross-network messaging harness | **SIMULATED** message envelope only; not trustless bridging | Test suite |
| Four-node corporate topology | **UNVERIFIED locally**; 3-node OrbStack lab used, corporate identities co-located on node 3 | [docs/NETWORK_TOPOLOGY.md](docs/NETWORK_TOPOLOGY.md) |
| DigitalOcean, Headscale and Ansible staging | **PROPOSED / UNVERIFIED**; Terraform, Headscale and Ansible definitions are present and validated, but not applied | [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md) |
| Nix development environment | **VALIDATED** by the Nix flake checks in CI | [flake.nix](flake.nix), [docs/CI_CD.md](docs/CI_CD.md) |
| CI and protected staging workflow | **DEFINED** and runs on pull request #22 | [.github/workflows](.github/workflows) |

## Important boundaries

- **Not real money.** All balances, participants, instruments, trade data and transaction references are synthetic. There are no real customer accounts, customer funds, payment rails or custody arrangements.
- **Not legal finality.** The system distinguishes Besu consensus, Noto receipts, bank accounting booking, booking-centre finality and legal payment discharge. It never claims the last one.
- **Shared ledger first.** Real atomic PvP is implemented on one shared ledger using Noto/Atom. Cross-network settlement is a signed message-envelope harness and is not represented as atomic or trustless.
- **MMF units are not Noto tokens.** Cash is represented in Noto deposit tokens; fund units are a separate internal fund liability. On-chain unit tokenisation and ETF issuance are proposed work.
- **No production controls.** The bearer-token IAM, synthetic compliance engine, local SQLite state and local chain bridge are suitable for a proof of concept, not production banking.
- **Cloud and approvals.** The staging blueprint creates no DigitalOcean resources by default, is not executed by CI on pull requests, and requires a protected GitHub environment plus explicit approval for any paid-resource operation.
- **Audit views are not production controls.** `/explorer`, `/platform` and the optional Blockscout instance are read-only local audit aids. Audit roles can see cross-participant records; Blockscout indexes only public EVM state and is not the system of record.

## Quick start: simulated local environment

Python 3.11+ is required. The pinned dependencies are in [requirements-dev.txt](requirements-dev.txt).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
./scripts/test/all.sh
.venv/bin/python -m agora.cli demo
.venv/bin/python -m agora.cli serve
```

The CLI demo creates synthetic participants and runs issuance, same-currency payment, FX and reconciliation flows. `serve` binds only to loopback unless `--allow-non-loopback` is explicitly supplied.

Create a local API token and call the API:

```bash
.venv/bin/python -m agora.cli token issue ACT-CORP-A
.venv/bin/python -m agora.cli serve
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8000/accounts
```

The API exposes OpenAPI documentation at `http://127.0.0.1:8000/docs` while the server is running. Dashboard: `http://127.0.0.1:8000/dashboard`; its data endpoint requires an audit or reconciliation role.

### Explorer and platform map

Create an audit or reconciliation token, then open the read-only views while the server is running:

```bash
.venv/bin/python -m agora.cli token issue ACT-AUDITOR
.venv/bin/python -m agora.cli serve
# Browser: http://127.0.0.1:8000/explorer and http://127.0.0.1:8000/platform
```

Paste the token into the page's **Audit access** panel. The views also accept a token already stored in the browser tab by the dashboard. They are public HTML shells and fetch all data with the bearer token; no records are embedded in the HTML. The platform map polls its read-only topology endpoint every 20 seconds while the tab is visible. See [docs/EXPLORER.md](docs/EXPLORER.md) for search coverage, roles, API endpoints and boundaries.

### Nix

```bash
nix develop
./scripts/test/all.sh
./scripts/verify/environment.sh
nix flake check
```

The flake pins Python dependencies, Node 24, kind, kubectl, Helm, Terraform, shellcheck and test tooling. Ansible is validated separately in the infrastructure CI job because nixpkgs' Ansible wrapper exports a conflicting Python 3.14 path. FastAPI and Pydantic are built without their upstream test inputs (which otherwise pull heavy test-only extras such as pydantic-extra-types, python-ulid and SciPy); the rest of the Python closure comes from the pinned nixpkgs packages. Agora's own tests still run in the flake check. Terraform is BSL-licensed, so the pinned nixpkgs import sets `allowUnfree` for the development shell. The Nix environment is validated in CI; see [docs/CI_CD.md](docs/CI_CD.md).

## Real local chain run

The real-chain stack was executed and verified on a local **OrbStack Kubernetes** cluster with three Paladin nodes and three Besu nodes. Paladin v1.0.0 used the chart and operator v1.0.0; Besu was 25.8.0; Postgres was 17.6. The run recorded one same-currency Noto transfer, one EUR→USD Noto FX PvP settlement, one USD→CHF Noto FX PvP settlement, real EAS attestations and a full reconciliation with zero findings.

```bash
# Prerequisites: OrbStack with Kubernetes enabled, Docker, kubectl, Helm.
kubectl config use-context orbstack
./scripts/deploy/local-orbstack-up.sh

# In a second terminal: start the bridge that talks to the Paladin nodes.
cd integrations/chain-bridge
npm ci
npm run build
node dist/server.js

# In another terminal: run the synthetic business flow against the real chain.
cd ../..   # back to the repository root
AGORA_TOKEN_ADAPTER=paladin \
AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/real-chain-smoke.py

# Read-only explorer/topology verification against the same real chain.
AGORA_TOKEN_ADAPTER=paladin \
AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/explorer-topology-smoke.py
```

Serve the API with the same adapter environment variables and an audit token to use `/explorer` and `/platform` against this real-chain data. Set `AGORA_BLOCKSCOUT_URL=http://127.0.0.1:4000` if the optional Blockscout stack is running; see [docs/BLOCKSCOUT.md](docs/BLOCKSCOUT.md).

The verification script expects a fresh chain: Noto supply must be zero before it issues the test deposits. On an already-used local chain, reset the local lab with `./scripts/deploy/local-orbstack-down.sh` and start it again, or keep the existing recorded evidence. Do not point these scripts at production or customer systems.

The local up script works around a resource-limit problem in the upstream operator: it hard-codes a one-second JVM liveness timeout. On the local 8 GB cluster this caused boot loops under load. After the system contracts deploy, the script pauses the operator and applies tolerant probes. This is a local lab workaround; see [docs/OPERATIONS.md](docs/OPERATIONS.md).

Evidence from the recorded run is in:

- [evidence/real-chain-verification.json](evidence/real-chain-verification.json) — Noto/EAS end-to-end flow.
- [evidence/real-adapters-smoke.json](evidence/real-adapters-smoke.json) — EAS lifecycle and Pente privacy group.
- [evidence/explorer-topology-verification.json](evidence/explorer-topology-verification.json) — explorer search/detail, real EAS verification and live topology.
- [evidence/README.md](evidence/README.md) — provenance and interpretation.

## Optional Blockscout explorer

Blockscout is an optional third-party block explorer for the local Besu devnet. It is separate from the Agora explorer: it indexes public EVM state and does not replace the payment, evidence or reconciliation views. Current Blockscout releases are not published as public images, so the repository builds pinned source tags locally and runs in reduced mode because this lab has no TRACE API and is not an archive node. Only loopback port 4000 is published. It is running locally as of 2026-12-20: UI and API health were verified, the block/transaction index matched the chain head, and known transactions were found. Noto's private token semantics are not represented in Blockscout's public token catalog. See [docs/BLOCKSCOUT.md](docs/BLOCKSCOUT.md) for commands, limits and the recorded local result.

## Repository map

| Path | Purpose |
| --- | --- |
| [agora/](agora) | Python modular monolith: domain model, ledger, payments, FX, compliance, evidence, reconciliation, ISO 20022, funds, treasury, API and CLI |
| [agora/explorer.py](agora/explorer.py), [agora/explorer_ui.py](agora/explorer_ui.py), [agora/platform_ui.py](agora/platform_ui.py) | Read-only explorer search/detail services, topology assembly and browser pages |
| [agora/adapters/](agora/adapters) | Simulated, Paladin/Noto and on-chain EAS adapters, plus the HTTP chain-bridge client |
| [integrations/chain-bridge/](integrations/chain-bridge) | Node/TypeScript bridge to real Paladin Noto, Pente, EAS, Atom and Besu |
| [config/local.json](config/local.json) | Synthetic participants, legal issuers, accounts, actors, oracle policy and FX configuration |
| [schemas/eas_schemas.json](schemas/eas_schemas.json) | Six EAS evidence schemas (Python and Node share them) |
| [schemas/iso20022/](schemas/iso20022) | Eight official pinned ISO 20022 XSDs and provenance |
| [network/](network) | Paladin/Besu chart values, Kubernetes kind configuration and local runtime evidence |
| [scripts/deploy/](scripts/deploy) | OrbStack and kind lab lifecycle scripts |
| [scripts/verify/](scripts/verify) | Environment, ISO provenance, real-chain and real-adapter verification |
| [scripts/test/](scripts/test) | Test runner that emits machine-readable evidence |
| [infrastructure/](infrastructure) | Terraform, Ansible and Headscale staging blueprint; optional pinned Blockscout Compose stack under [infrastructure/blockscout](infrastructure/blockscout) |
| [scripts/deploy/local-blockscout.sh](scripts/deploy/local-blockscout.sh) | Optional local Blockscout build/run/down helper; no cloud resources |
| [docs/](docs) | Architecture, financial model, topology, finality, security, build status, decisions, risks, explorer and CI documentation |
| [.github/workflows/](.github/workflows) | CI, release and protected staging workflows |

## Tests

```bash
./scripts/test/all.sh        # full Python suite, writes evidence/test-results.json
.venv/bin/ruff check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
.venv/bin/ruff format --check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
.venv/bin/python scripts/verify/check-ui-javascript.py
```

The suite covers money precision, deposit issuance/redemption, same-currency and cross-centre payments, FX quotes and PvP failure, compliance rejection, EAS verification/revocation/expiry, bank/Noto reconciliation, ISO 20022 official XSD ingestion, API, fund subscriptions/redemptions, treasury, cross-network message security, correlation and retries, plus explorer search/detail and topology aggregation. A mapping from the 25 requested test scenarios to the tests is in [docs/TESTING.md](docs/TESTING.md). Real-chain checks are separate high-friction integration runs and are not part of the unit-test suite; they are recorded in the evidence files.

## Technical documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Financial model and accounting](docs/FINANCIAL_MODEL.md)
- [Network topology and Architecture A/B analysis](docs/NETWORK_TOPOLOGY.md)
- [Settlement and finality](docs/SETTLEMENT_FINALITY.md)
- [Security model](docs/SECURITY.md)
- [Build status and evidence](docs/BUILD_STATUS.md)
- [CI/CD and release process](docs/CI_CD.md)
- [Decisions](docs/DECISIONS.md)
- [Risks and unresolved issues](docs/RISKS.md)
- [Testing map](docs/TESTING.md)
- [API guide](docs/API.md)
- [Operations](docs/OPERATIONS.md)
- [Infrastructure blueprint](docs/INFRASTRUCTURE.md)
- [Explorer and live platform map](docs/EXPLORER.md)
- [Optional local Blockscout](docs/BLOCKSCOUT.md)

## Open items

The following are intentionally not claimed as complete: independent legal-entity operation on separate databases/hosts, a separate fourth corporate cluster, on-chain fund/ETF units, production IAM/HSM/key management, real bank/payment-rail integration, a live oracle feed, trustless cross-network settlement, and an applied DigitalOcean staging environment. See [docs/BUILD_STATUS.md](docs/BUILD_STATUS.md) and [docs/RISKS.md](docs/RISKS.md) for the complete list.
