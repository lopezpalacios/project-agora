# Build status and evidence

**Snapshot date:** 2026-12-20 (Europe/Lisbon).
**Branch:** `feat/m0-m2-local-network-and-booking-centres`. **Pull request:** [#22](https://github.com/lopezpalacios/project-agora/pull/22). **CI:** the required checks on that pull request are the hosted verification result.
**Tests at snapshot:** 121 passed, 0 failed, 0 skipped (local Python suite). Real-chain verification: recorded and `MATCHED`.

This document separates what is implemented and verified from what is simulated, proposed or unverified. A passing local test is not evidence of production readiness.

## Delivered in this build

- A working Python 3.11+ modular-monolith control plane (FastAPI, CLI, SQLite).
- Exact minor-unit money, per-legal-issuer bank journals and booking confirmations.
- Same-currency, cross-booking-centre routing and FX payment sagas with idempotency, compliance, quote expiry, PvP failure handling and finality separation.
- Real local chain integration: Paladin v1.0.0 Noto, Pente, official Atom/AtomFactory PvP and EAS v1.4.0 on Besu 25.8.0.
- Real end-to-end evidence for EUR/USD/CHF Noto issuance, one same-currency payment and two FX PvP settlements with reconciliation `MATCHED`.
- Real EAS language/lifecycle evidence (attest, verify, revoke, expiry) and a real Pente privacy group with outsider denial.
- Eight official pinned ISO 20022 XSDs with a provenance hash check and a tested XML gateway.
- Six EAS schemas shared by Python and Node, explicit revocation/expiry verification and hashed transaction IDs.
- A synthetic signed oracle, synthetic compliance, fund service and treasury service.
- Reconciliation covering bank, Noto supply, journals, confirmations, evidence, ISO, duplicate and partial records.
- Cross-network message harness (signature, source proof, nonce, deadlines, idempotent inbox, retry) explicitly not settlement.
- Local lab lifecycle scripts for OrbStack and kind; pinned container builds; Compose.
- Nix flake/environment and checks; Python 3.11+; Node 24; Terraform/Ansible/Headscale blueprint.
- A read-only audit explorer (`/explorer`) and a live logical platform map (`/platform`), with bearer-token access, record search, evidence verification, node checks, token-address metadata and an accessible holder graph.
- Bridge `/network/status` JSON-RPC node checks and a read-only explorer/topology verification script for the real chain.
- An optional local Blockscout Compose stack using pinned current source tags, reduced mode for the non-archive/no-TRACE lab, and validated nginx proxy configuration. The source build and block/transaction index were executed locally on 2026-12-20; see [BLOCKSCOUT.md](BLOCKSCOUT.md).
- CI workflows, release workflow, protected manual staging workflow, issue/PR templates, CODEOWNERS, Dependabot and docs.

## Milestone status

| Milestone | Scope | Status |
| --- | --- | --- |
| M0 | Technology verification and constraints | **Complete locally.** Versions and upstream APIs verified by execution; no invented APIs. |
| M1 | Reproducible local environment | **Mostly complete.** OrbStack 3-node devnet, local bridge, pinned Python/Node deps, containers, Nix. The original 4-node kind attempt was unstable and is not claimed. Hosted CI validation is defined on the pull request. |
| M2 | Booking centres and Noto deposit tokens | **Partial / verified.** Three legal issuers own separate Noto tokens on the shared ledger; real mint/transfer and reconciliation verified. Independent legal-entity operations and a separate fourth corporate cluster are not verified. Cross-booking-centre same-currency is a participant-centre routing distinction, not two same-currency legal issuers. |
| M3 | Corporate, treasury and payments | **Complete for the PoC.** Same-currency, FX, quote/accept, controls, API, idempotency, runbook and tests. |
| M4 | Compliance and EAS | **PoC complete.** Deterministic synthetic compliance, manual overrides, real EAS attestations and lifecycle checks; no production compliance or regulatory rulebook. |
| M5 | FX and PvP | **Verified locally.** Real Noto PvP via official Atom for EUR→USD and USD→CHF; honest PvP finality boundaries; failure tests. |
| M6 | Cross-network analysis/adapters | **Analysis + simulated harness only.** Not connected to settlement, not trustless, no cross-ledger token movement. |
| M7 | Reconciliation | **Complete for the PoC.** Full and transaction runs, findings, tests and real-chain `MATCHED`. |
| M8 | Funds / ETF-style product | **Partial / synthetic.** MMF-style internal unit ledger, NAV, subscriptions/redemptions and tests; units are not Noto tokens and not on-chain. |
| M9 | DigitalOcean staging and Headscale | **Proposed / not applied.** Terraform, Headscale and Ansible definitions validate; no cloud resources were created and the hosted staging flow is unverified. |

## Real-chain verification record

Evidence files:

- [evidence/real-chain-verification.json](../evidence/real-chain-verification.json) — application end-to-end run against real Noto/EAS.
- [evidence/real-adapters-smoke.json](../evidence/real-adapters-smoke.json) — EAS lifecycle and Pente privacy tests.
- [evidence/explorer-topology-verification.json](../evidence/explorer-topology-verification.json) — read-only real-chain explorer search/detail, live EAS verification and topology snapshot.
- [evidence/blockscout-verification.json](../evidence/blockscout-verification.json) — optional Blockscout health, UI, index, transaction/contract and token-catalog checks.
- [evidence/README.md](../evidence/README.md) — how to read the evidence.

Chain versions and observed topology:

| Component | Version / observation |
| --- | --- |
| Kubernetes | OrbStack Kubernetes (`orbstack` context) |
| Besu | 25.8.0 |
| Paladin | v1.0.0; chart and operator 1.0.0 |
| PostgreSQL | 17.6 |
| System contracts | 30 smart-contract deployments reached `Success`; node1/node2/node3 registrations published |
| EAS | 1.4.0, deployed from vendored ABIs/bytecode; six Agora schemas registered |
| Real Noto issuer tokens | EUR `0xe4f45f50e9603e8730e8ddd31b2b8be12ea2c637`; USD `0x4c1279ccde5fe182735b78c2f6e0d5dd0bc6a7e9`; CHF `0x55b602c54f7656df7f20c64cd8da2353ad616d47` |
| EAS/SchemaRegistry | `0xf044172996c176ac6a42851c78c74c598d1569f0` / `0x4a68ed0aa0cbb7c71ee37ddc23508fd3f6b310b2` |
| Same-currency payment | `REAL-SAME-CCY-1`, payment `PAY-73CE47B88C0146E59A63`, SETTLED |
| FX EUR→USD | `REAL-FX-EUR-USD-1`, payment `PAY-E2841973CF2F42C2BD89`, SETTLED; source 1,000,000 minor, delivery 1,080,959 minor |
| FX USD→CHF | `REAL-FX-USD-CHF-1`, payment `PAY-56CD559F815F4633ACDC`, SETTLED; source 1,000,000 minor, delivery 860,370 minor |
| Reconciliation | `MATCHED`, 0 findings, run `RUN-8D86F37049724ED9B2D7` |

The explorer/topology verification against the same recorded chain is in `evidence/explorer-topology-verification.json`; it records the node block checks, token addresses/supplies, a valid real EAS attestation and the assembled holder graph counts. The public page shells were additionally exercised in headless Chromium against a real-adapter API instance; see [EXPLORER.md](EXPLORER.md) for what that does and does not establish.

The real chain is a **three-node** lab, not four nodes. Corporate, FX-LP, fund and orchestrator identities are co-located on node3. The fourth corporate environment requirement remains unverified.

The chain was later affected by the upstream operator's one-second JVM liveness probes under local 8 GB pressure. The operator was paused and tolerant probes were applied after bootstrap. This does not change the recorded transactions or EAS receipts, but means the local lab requires the documented operational workaround. See [NETWORK_TOPOLOGY.md](NETWORK_TOPOLOGY.md).

## Test evidence

- `./scripts/test/all.sh` → 121 passed, 0 failed, 0 skipped. The machine-readable summary is [evidence/test-results.json](../evidence/test-results.json); the raw JUnit XML under `evidence/runtime/` is ignored by Git.
- Ruff lint and format checks were run locally on the Agora code and verification scripts.
- ShellCheck passes on `scripts/*.sh` and `scripts/*/*.sh`; actionlint validates the GitHub workflows (including inline shell).
- pip-audit found advisories in `cryptography 46.0.7`; it was upgraded to `51.0.1` and runtime/dev requirements now audit clean. The first hosted CI run exposed this.
- ISO provenance check: 8/8 official XSDs matched their pinned SHA-256 values.
- Embedded explorer/platform JavaScript passes `node --check` through `scripts/verify/check-ui-javascript.py` (also a CI node-job step).
- Terraform: format/init/validate passes; the default plan creates no resources; provider lock includes Linux and macOS hashes.
- Ansible syntax check passes; Headscale YAML parses.
- Explorer/topology verification: `scripts/verify/explorer-topology-smoke.py` read-only run recorded in `evidence/explorer-topology-verification.json`.
- Headless browser spot-check: the explorer and platform pages were driven locally in headless Chromium against the real-adapter API (search, payment drill-down, live EAS verification, graph selection, and Blockscout transaction/address links when configured). This is a manual check, not a CI job; see [EXPLORER.md](EXPLORER.md) and [BLOCKSCOUT.md](BLOCKSCOUT.md).
- Optional Blockscout: Compose config and nginx syntax pass; the pinned source build ran and the local stack returned a healthy UI/API with block 776 equal to the chain head 776. The Noto token catalog lookup returned 404; see [BLOCKSCOUT.md](BLOCKSCOUT.md) and `evidence/blockscout-verification.json`.

The requested test-scenario mapping, including the partial coverage items, is in [TESTING.md](TESTING.md). Real-chain checks are not part of pytest and are not counted in the 121.

### Nix

The repository has a pinned `flake.nix`/`flake.lock` dev shell with pinned Python/Node/Kubernetes/Terraform tooling and two checks (`python-tests`, `shell-syntax`). FastAPI and Pydantic are built without their upstream test inputs at the pinned nixpkgs revision; this avoids heavyweight test-only closures (pydantic-extra-types, python-ulid and SciPy) and an upstream `python-ulid` test failure. Library sources are unchanged, the rest of the Python closure uses the pinned nixpkgs packages, and Agora's own tests still run in the flake check. This is disclosed in the flake and in [DECISIONS.md](DECISIONS.md).

### CI

The workflows in `.github/workflows` are the hosted verification gate: lint/shellcheck/docs/ISO provenance, Python tests, bridge build and audit, Nix checks/tests, secret and dependency scans, Terraform/Ansible validation, and container builds. The node job also syntax-checks the embedded explorer/platform JavaScript. The container job validates the optional Blockscout Compose file and nginx syntax, but deliberately does not build Blockscout images or index the chain. Real-chain verification remains manual/recorded. The release workflow is tag-only; the staging workflow is manual and protected. Final check results are visible on pull request #22.

## Known limitations and remaining work

1. **Not a bank, no real money.** Synthetic accounts, balances, participants and funds; no real customer data; no legal discharge.
2. **Independent legal-entity operation is not proven.** The control plane is one SQLite DB; the real chain is shared; corporate identities share node3. A four-node/multi-cluster topology is unverified.
3. **Cross-network settlement is not implemented.** Only the signed message harness exists.
4. **No process-crash recovery for chain-to-ledger divergence and no automated PvP lock recovery.**
5. **No on-chain fund/ETF units.**
6. **No production IAM, HSM/KMS, mTLS, rate limiting, backup, monitoring or incident response.**
7. **No official ISO scheme rulebook validation or full outbound message lifecycle.**
8. **Staging infrastructure is unverified and unprovisioned.** Headscale TLS/preauth automation and Paladin deployment on cloud droplets are incomplete.
9. **Real-chain verification is manual and not in PR CI;** high-friction tests are recorded in `evidence/`.
10. **Nix upstream package test override** is disclosed.
11. **Local lab probe workaround** is not a production lifecycle practice.
12. **GitHub Actions are pinned by major tag, not commit SHA**; Dependabot is configured.

No claim is made that these limitations are solved. They are the work remaining before any pilot would be justified.

## What is explicitly not claimed

- That deposit tokens are legal deposits or protected/insured products.
- That a chain payment discharge is legal payment finality.
- That the three nodes are independent legal entities with independent operations.
- That cross-network settlement is atomic, trustless or integrated.
- That fund units are bank deposits, Noto tokens or on-chain assets.
- That the synthetic oracle, compliance policy or ISO business rules are market/regulatory standards.
- That the DigitalOcean/Headscale blueprint has been run.
- That the project is affiliated with BIS, central banks or the public Project Agorá initiative.
