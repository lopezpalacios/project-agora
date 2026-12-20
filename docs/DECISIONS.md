# Architecture and delivery decisions

**Status:** decisions recorded for this proof of concept. Each decision has an explicit scope and revisit trigger.

## ADR-001 — Paladin Noto and Pente are the token/privacy path

- **Decision:** use Paladin v1.0.0 with its Noto token domain for deposits and Pente for privacy-group demonstration. No substitute token framework or privacy network is introduced.
- **Why:** the mandate names these technologies; the local Paladin SDK exposes deploy/mint/transfer/burn balances, supply operations and the Pente privacy-group API.
- **Consequences:** the real path depends on Paladin/Besu versions and devnet identities. The simulated default adapter exists so offline tests remain possible, but it is labelled as simulation.
- **Revisit:** when upstream Paladin changes its SDK/APIs, raises supported versions, or when a production deployment requires a different approved stack.

## ADR-002 — One shared ledger for the verified atomic PvP

- **Decision:** implement real atomic PvP on a single shared Besu/Paladin devnet. Treat multi-ledger settlement as Architecture B analysis plus a message-level harness, not as implemented settlement.
- **Why:** official Noto PvP/Atom is atomic only within a shared chain. Claiming atomicity across separate ledgers without an explicit protocol would be false.
- **Consequences:** the local chain is a single point of failure. Legal-issuer separation is a policy/accounting boundary, not a network boundary.
- **Revisit:** when a jurisdiction/regulatory design requires separate ledgers; then an explicit cross-ledger settlement protocol and legal analysis are needed.

## ADR-003 — Use official Paladin Atom/AtomFactory for PvP

- **Decision:** reuse the official v1.0.0 Atom and AtomFactory artifacts and sequence (`lock`, `prepareUnlock`, Atom creation with two unlock calls, delegate locks, execute) rather than writing a custom escrow or coordinator.
- **Why:** it is the upstream mechanism; a custom contract increases security and correctness risk.
- **Consequences:** PvP success depends on the official contracts being deployed by the operator and on compatible Noto contracts. The bridge records handles and supports abort. The token layer is not the bank accounting transaction.
- **Revisit:** on an upstream change or if institutional requirements need a different settlement contract/protocol.

## ADR-004 — EAS is evidence, never money movement

- **Decision:** use EAS v1.4.0 on the base Besu ledger for process evidence. EAS records cannot create finality or move deposits.
- **Why:** attestations provide tamper-evident process evidence; treating them as settlement would conflate layers.
- **Consequences:** EAS write failure can fail a payment step, but EAS success does not settle it. Final payment evidence is created after booking-centre finality.
- **Revisit:** if a privacy-preserving evidence design or production attestation policy is required.

## ADR-005 — Verify EAS beyond `isAttestationValid`

- **Decision:** bridge/Python verification explicitly checks revocation time, expiry and references rather than relying only on EAS's existence check.
- **Why:** `isAttestationValid` only reports existence; revoked/expired attestations would otherwise be accepted.
- **Consequences:** local and real EAS verification tests include revoked and expired evidence; reconciliation can flag revoked evidence.
- **Revisit:** if a future EAS version changes these semantics.

## ADR-006 — EAS data minimisation by hashing raw transaction IDs

- **Decision:** the public EAS `transactionId` field stores a SHA-256 digest of the synthetic raw transaction ID. The control-plane store retains the raw ID for internal correlation.
- **Why:** EAS data is public on the ledger; raw business identifiers should not leak by default.
- **Consequences:** public observers cannot reconstruct raw transaction IDs; internal correlation and audit remain possible. This is not sufficient for real confidential data.
- **Revisit:** with a production privacy design for public chain data.

## ADR-007 — EAS ABIs/bytecode vendored; build toolchain removed from runtime

- **Decision:** vendor EAS and SchemaRegistry ABI/bytecode artifacts from pinned `@ethereum-attestation-service/eas-contracts@1.9.0` and import them locally. The EAS npm package and Solidity compiler toolchain are not runtime dependencies.
- **Why:** the EAS package pulled 214 packages including hardhat and other build tooling with high-severity audit findings. The bridge only needs ABI/bytecode at runtime.
- **Consequences:** runtime `npm audit --omit=dev` is clean. Recompiling/regenerating artifacts requires deliberately installing pinned tooling. EAS artifact provenance is recorded in the repository.
- **Revisit:** when upstream EAS publishes a cleaner runtime package or the bridge needs new contract features.

## ADR-008 — SQLite modular monolith for the control plane

- **Decision:** implement the control plane as a Python modular monolith using SQLite and FastAPI.
- **Why:** a PoC must be inspectable and testable in one process; service boundaries are kept explicit but not deployed as independent services.
- **Consequences:** no HA, no horizontal scale, no multi-writer database, no production-grade backup. SQLite is clearly marked as unsuitable for production banking.
- **Revisit:** before any multi-institution deployment or load/HA requirement.

## ADR-009 — Exact integer/Decimal money and explicit currencies

- **Decision:** represent money in minor units (`Money`) or precise `Decimal`; reject floats and sub-minor precision. Use per-issuer currencies and avoid implicit conversions.
- **Why:** binary floating-point is unacceptable for money; rounding must be deterministic.
- **Consequences:** FX pricing quantises the rate to eight decimals and the delivery amount to minor units with half-up rounding; tests cover rounding and rejection.
- **Revisit:** if a real system needs different currency exponents or rounding rules; then currency metadata and ISO rules must be expanded.

## ADR-010 — ISO 20022 XSDs are official and pinned; business rules are synthetic

- **Decision:** vendor eight official ISO 20022 XSDs with SHA-256 provenance, parse under hardened lxml settings, and separately apply synthetic Agora business rules.
- **Why:** official schemas give real structural validation; business/market-practice rules are jurisdiction/clearing-system decisions not in the XSDs.
- **Consequences:** no claim of official scheme rulebook validation; outgoing message construction and full pain/pacs flow orchestration are not implemented.
- **Revisit:** when real scheme rulebooks and a production messaging gateway are in scope.

## ADR-011 — Three-node local lab and explicit node-4 limitation

- **Decision:** use a three-node Paladin/Besu lab on OrbStack Kubernetes and co-locate corporate/fund/orchestrator identities on node3. Document the fourth corporate environment as unverified future work.
- **Why:** the four-node lab was unstable in the local 8 GB environment; upstream's 1-second liveness probes boot-looped under load. The three-node lab was installed and verified.
- **Consequences:** the lab does not prove independent corporate administration or a separate fourth cluster. The local operator is paused and probes are patched after bootstrap.
- **Revisit:** with a larger/cluster-isolated environment or upstream probe fixes.

## ADR-012 — No on-chain MMF/ETF units in this PoC

- **Decision:** model fund units in a separate internal service; cash moves through Noto deposit tokens. Do not represent units as Noto tokens or a bank deposit.
- **Why:** the PoC must first demonstrate deposit tokenisation, payments, FX and reconciliation with honest boundaries; tokenised fund units/ETF require a separate legal and product design.
- **Consequences:** fund tests verify units are not deposit tokens. On-chain fund-unit tokenisation is proposed.
- **Revisit:** when a fund product, transfer restrictions, eligibility and legal analysis are specified.

## ADR-013 — Staging blueprint defaults off and requires protected approval

- **Decision:** commit Terraform/Ansible/Headscale definitions with enable flags false, Headscale `prevent_destroy`, no public admin RPC and no PR-triggered apply. Staging runs only through protected manual workflow.
- **Why:** cloud resources cost money and can create security exposure; approval and explicit intent must be required.
- **Consequences:** staging is unverified in this build. Some steps (preauth key generation, Paladin deployment on cloud hosts) remain manual/proposed.
- **Revisit:** after approval, credential setup and a dry run in a dedicated staging account.

## ADR-014 — Bridge as a local, token-optional trust boundary

- **Decision:** keep chain access behind a local Node bridge with optional shared token, binding to loopback by default; expose the bridge container only on `127.0.0.1` in Compose.
- **Why:** avoid direct Paladin/EAS credentials in the Python app and keep chain dependencies replaceable; local simplicity.
- **Consequences:** bridge authentication is not production mTLS and is token-optional by default. There is no per-endpoint authorization of chain capabilities. The bridge is not safe to expose publicly.
- **Revisit:** before multi-user or cross-host use; add mTLS, per-principal authorization, secret management and audit.

## ADR-015 — Nix dev shell disables FastAPI/Pydantic test closures

- **Decision:** pin nixpkgs and the flake lock; build the devShell/check environment with Nix; disable upstream tests and test inputs only for FastAPI and Pydantic via the interpreter's `packageOverrides`.
- **Why:** those packages' test closures pull unrelated heavy dependencies (pydantic-extra-types, python-ulid, SciPy via optional test dependencies) and at the pinned nixpkgs revision `python-ulid` has a failing upstream test. The remaining Python dependency closure uses standard pinned nixpkgs packages and binary caches. Library sources are unchanged.
- **Consequences:** Nix does not run the FastAPI/Pydantic upstream test suites; Agora's own tests and shell checks do run in `nix flake check` and the dev shell. The policy is visible in `flake.nix` and documented.
- **Revisit:** on each nixpkgs update; replace this with a pinned pip/wheel environment or enable those tests when the dependency closures are tractable.

## ADR-016 — Explorer and topology are read-only facades over the control plane

The explorer and platform map share the control-plane SQLite store and adapter surfaces rather than introducing a second search index or database. JSON reads require `audit.read` or `reconciliation.run`; HTML shells embed no data. The platform map's node rows are bridge JSON-RPC reachability checks, not a monitoring stack. This keeps the audit views consistent with the powers they describe and avoids a second source of truth. It also means they inherit the local role model's broad cross-participant visibility.

## ADR-017 — Optional Blockscout is source-built and reduced-mode only

Blockscout is optional public-EVM inspection, not the payment system of record. Because current official Blockscout images are not public while the public images are pre-security-fix releases, the repository pins backend/frontend source tags and builds them locally. The local Besu node has no TRACE API and is not archive, so internal transactions, rewards, pending transactions and archival balances are disabled. The stack publishes only nginx on loopback port 4000. CI validates Compose and proxy syntax, not image builds or index completeness.
