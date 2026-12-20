# Risks and unresolved issues

**Status snapshot:** local PoC. Severity is relative to a production institutional deployment, not to a local lab. "Mitigated in PoC" means a control exists in the code or documentation, not that the risk is acceptable for production.

| ID | Risk | Severity | Current state and mitigation |
| --- | --- | --- | --- |
| R-01 | Legal/regulatory characterization: tokens are not bank deposits in law, legal discharge is not implemented, and the project is unaffiliated with the public Project Agorá initiative | High | Explicit disclaimers in README, settlement, financial model and UI/API evidence. No legal opinion. Must be resolved before any real use. |
| R-02 | Independent legal entities are not operationally independent in the local lab: one control-plane DB, shared ledger, corporate identities on node3 | High | Architecture and build status disclose it. A four-node and multi-database topology remains unverified. |
| R-03 | Separate fourth corporate cluster/network is not demonstrated | High | Documented as unverified; local topology uses 3 nodes and co-locates corporate/FX/fund identities on node3. |
| R-04 | Cross-network settlement is not atomic, trustless or integrated | High | Only a signed message harness exists, with no token movement or payment-orchestrator wiring. Clearly labelled simulated/analysis. |
| R-05 | Single shared ledger is a systemic outage/centralisation point | Medium/High | Accepted for the PoC to achieve real atomic PvP. Architecture B analysis and staged future work documented. |
| R-06 | Chain transaction and SQLite accounting are not atomic | Medium | Token receipts precede journal posting; reconciliation is a detective control. Failure tests cover no one-sided token finality, but a crash between commit and bookkeeping can leave a mismatch. Automated recovery is not implemented. |
| R-07 | A failed PvP/lock or bridge restart can leave locked positions or lost handle knowledge | Medium | Adapter/abort paths, failure tests, local handle state; no operator recovery tooling or automated lock expiration tested on-chain. Bridge restart preserves recorded handles but not every in-memory/on-chain nuance. |
| R-08 | Pente privacy-group handle is cached in memory in the bridge; restarts lose the handle | Medium | Known limitation. The privacy group itself survives; the bridge's group lookup cache does not. Not production-ready. |
| R-09 | EAS public attestation data can leak metadata or be unavailable; revocation/expiry semantics must be checked explicitly | Medium | Data minimisation via hashed transaction IDs and explicit revocation/expiry checks; public-chain confidentiality still not suitable for real confidential data. |
| R-10 | Synthetic oracle and compliance engine are not market or regulatory controls | High | Labels, signatures, freshness/outlier checks, deterministic policy and tests; no live feed, no regulatory rulebooks, no model validation. |
| R-11 | No production IAM, HSM/KMS, mTLS, token expiry/rotation or per-principal chain authorisation | High | Local bearer tokens hashed, roles enforced in service layer; bridge optional token. Production gaps listed in SECURITY.md. |
| R-12 | Local API/bridge can be exposed insecurely if republished; default is loopback but container/NodePorts need care | High | Compose publishes to 127.0.0.1; non-loopback binding requires `--allow-non-loopback`; docs warn. No network TLS. |
| R-13 | SQLite lacks HA, backup, multi-writer scaling and production audit integrity | Medium | Accepted for PoC; reconciliation and event log; not production bank infrastructure. |
| R-14 | Upstream Paladin operator liveness probes are too aggressive for the local VM; operator paused and probes modified | Medium | Local-only workaround script; documented. A Helm upgrade can reset it. Not a production pattern. |
| R-15 | Nix disables upstream tests for FastAPI and Pydantic (test-only inputs pull heavy extras and one upstream test failure) | Low/Medium (build integrity) | Disclosed in flake and build status. Library sources unmodified, remaining Python closure is standard nixpkgs, and Agora's own test suite still runs in the Nix flake check. Revisit when the pinned nixpkgs packages/inputs build cleanly. |
| R-16 | ISO 20022 business validation is synthetic and not official scheme/market practice | Medium | Official XSDs are used; synthetic rules explicitly labelled. Outbound messaging, full camt/pacs lifecycle and scheme rulebooks are not complete. |
| R-17 | Fund units are not on-chain and could be confused with bank deposits/Noto | Medium | Separate internal ledger and tests asserting non-deposit status; on-chain fund/ETF units are proposed. |
| R-18 | Staging blueprint is unverified, could incur cost, and Headscale config/TLS/preauth automation is incomplete | Medium/High | Defaults create no resources, environment approval + exact confirmation, `prevent_destroy`, no PR apply. No apply/test in this build; Headscale TLS tunnel and preauth automation remain proposed. |
| R-19 | CI workflows have not yet been run against a hosted GitHub Actions runner in this build snapshot | Medium | Local tests, real-chain runs, Terraform/Ansible checks completed. Hosted CI is the next verification gate; results are reported on the PR. |
| R-20 | Automated test suite does not cover real network partitions, full process-crash recovery, real-chain burn or every API path; real-chain checks are manual | Medium | Honest coverage table in TESTING.md; recorded real evidence. Integration tests requiring Kubernetes are not in PR CI. |
| R-21 | Upstream smart-contract and SDK risk: official Atom/AtomFactory, Noto and EAS code has not been independently audited by this project | Medium | Pinned versions, real-chain evidence, no custom token contract. Production requires independent audits and incident response. |
| R-22 | Public naming/branding could imply affiliation with BIS/central-bank Project Agorá | Medium | README states independence and synthetic status. Avoid using logos/official marks. |
| R-23 | Missing monitoring, alerting, backup/restore and incident response | High for production | Explicitly listed as out of scope. Reconciliation is not monitoring. |
| R-24 | Secrets may be supplied insecurely before staging is configured | Medium | Gitignore, gitleaks CI, `.env.example` only, environment secrets documented. Operator discipline still required. |
| R-25 | GitHub Actions are pinned by major tags, not commit SHAs; upstream action compromise is possible | Medium | Version-pinned major tags and read-default permissions. Pin to SHAs for production. |

## Highest-priority work before any controlled pilot

1. Legal/regulatory and entity-structure design, including a real customer-money and deposit-liability analysis.
2. Independent security review of identity, signing, key custody, chain access and evidence privacy.
3. Independent legal-entity/network topology with separation of databases, operations and governance; resolve the fourth-node gap.
4. Production-grade target architecture (which may require Architecture B) with an explicit, audited cross-ledger settlement design if separate ledgers are mandatory.
5. Crash/restart recovery for chain-to-ledger divergence and PvP lock recovery.
6. Production IAM, HSM/KMS, mTLS, monitoring, backups, incident response and data protection.
7. Independent smart-contract audit and dependency-lock policy.
8. A protected staging environment with credentials and a full end-to-end rehearsal, including teardown of ephemeral participants.


## Explorer, topology and optional Blockscout

- The explorer and platform map deliberately expose cross-participant records to audit/reconciliation roles. There is no per-participant redaction, approval workflow or read-side audit logging beyond the local design.
- Node checks on the platform map are JSON-RPC reachability probes. They can show a node as reachable while consensus, disk or mempool health is degraded; they must not be used as an operational health dashboard.
- Blockscout is optional and source-built because current public images are not available; public images are pre-security-fix. If the source build is not run, the configuration is still only validated, not a verified runtime. Its reduced mode omits internal transactions, block rewards, pending transactions and archival balances, and it does not see Pente private state.
- Blockscout may expose public chain metadata to anyone who can reach port 4000. Keep the loopback binding; do not publish it. It is not a substitute for control-plane reconciliation or the Agora explorer.

## Residual risk statement

This repository is a well-tested engineering PoC, not a controlled production environment. Its strongest verified claim is limited to the local shared-ledger run and recorded evidence. It does not demonstrate that real money can move, that legal finality is achieved, or that independent institutions can safely interoperate across separate ledgers.
