# Contributing

This is a proof-of-concept repository. Contributions must preserve the honest boundary between implemented, simulated, proposed and unverified capabilities.

1. Work on a feature branch (for example `feat/...`); never commit directly to `main`.
2. Do not force-push shared branches.
3. Open a pull request and make the required CI checks pass.
4. Add tests for changed behaviour; if a scenario cannot be tested, document the gap rather than claiming coverage.
5. Never add real customer data, real funds, credentials, keys or production account identifiers.
6. Update architecture, financial-model, finality, security, decisions, risks and build-status docs when a boundary changes.
7. Do not introduce a substitute token framework or privacy framework in place of Paladin Noto/Pente.
8. Paid cloud or financial operations require explicit human approval and the protected staging workflow.

See [docs/TESTING.md](docs/TESTING.md), [docs/BUILD_STATUS.md](docs/BUILD_STATUS.md) and [docs/CI_CD.md](docs/CI_CD.md).
