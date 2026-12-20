# CI/CD and release process

**Status:** workflows are committed in `.github/workflows`. The CI run for this pull request is the authoritative result; the recorded local suite is 121 passed, 0 skipped. Real-chain verification is manual and evidence-backed rather than part of the pull-request CI.

## Workflows

### `.github/workflows/ci.yml`

Runs on pull requests, pushes to `main`/`develop` and manual dispatch. Jobs:

| Job | What it validates | Dependency |
| --- | --- | --- |
| `lint` | Ruff lint and format; ShellCheck; actionlint workflow validation; required documentation files; ISO 20022 XSD SHA-256 provenance; JSON parse checks | none |
| `python-tests` | Full Python suite via `scripts/test/all.sh`; JUnit XML and summary artifact | none |
| `node-build` | Locked bridge install, TypeScript build, embedded explorer/platform JavaScript syntax check, production dependency audit | none |
| `nix-check` | `nix flake check`; tests and environment verification inside the Nix shell | none |
| `security` | Gitleaks history/PR secret scan; `pip-audit` on runtime requirements | none |
| `infrastructure-validation` | Terraform format/init/validate; default plan creates no resources; Ansible syntax check; Headscale YAML parse | none |
| `container-build` | Build API and bridge images; smoke-test their health endpoints; validate the main Compose file and the optional Blockscout Compose + nginx configuration | **needs** lint, python-tests and node-build |

The dependency on the lint and test jobs is deliberate: broken tests or code hygiene stop the container build from running. The final branch-protection check set covers all seven jobs.

Key controls:

- **No cloud credentials are available to PR jobs.** The infrastructure job only validates and plans with default variables; it does not apply.
- **Tests are not skipped silently.** The suite reports 0 skipped; a failing test causes the script to exit non-zero. Real-chain checks are not in the unit suite and are clearly separated.
- **Artifacts:** the Python test job uploads `evidence/test-results.json` and the JUnit result even when the suite fails.
- **Nix:** FastAPI and Pydantic are built without their upstream test inputs to avoid heavyweight test-only closures (pydantic-extra-types, python-ulid and SciPy via optional test dependencies) and an upstream `python-ulid` test failure. Library sources are unchanged, the rest of the Python closure uses the pinned nixpkgs packages, and Agora's own tests still run in `nix flake check` and the Nix dev-shell job. This is documented in [BUILD_STATUS.md](BUILD_STATUS.md).
- **UI shell syntax:** the node job runs `scripts/verify/check-ui-javascript.py`, which imports the page renderers from Python and runs `node --check` on each embedded script. The browser interaction check is manual; this only guards against malformed embedded JavaScript.
- **Action versions:** actions are pinned to major versions. For a production repository, pin to commit SHAs and use Dependabot/renovation policy. Terraform provider and base image digests are pinned.
- **Security audit response:** pip-audit initially found advisories in cryptography 46.0.7. The pin was upgraded to 51.0.1; `pip-audit -r requirements.txt` and `-r requirements-dev.txt` both report no known vulnerabilities in the recorded local run. The first CI failure was fixed rather than suppressed.

### `.github/workflows/release.yml`

Triggered only by a version tag matching `v*`.

1. `verify` reruns lint and the full Python suite.
2. `api-image` and `bridge-image` build and push to:
   - `ghcr.io/<owner>/project-agora/agora-api`
   - `ghcr.io/<owner>/project-agora/agora-chain-bridge`
3. `github-release` creates a GitHub Release whose notes record:
   - commit SHA;
   - the repository's `flake.lock`;
   - Paladin/Besu/Noto/Pente/EAS and ISO versions;
   - image digests;
   - CI run link;
   - pointers to known limitations and risks.

No release tag was created in this build; the workflow is ready for a future release. Publishing images to GHCR requires the repository's packages permission and is not a paid-cloud deployment.

### `.github/workflows/deploy-staging.yml`

Manual `workflow_dispatch` only. **No pull request or push triggers it.** The job is attached to the GitHub Environment `staging`, which must be configured with required reviewers. Operation choices:

- `plan` — Terraform plan only;
- `apply` — requires exact confirmation `APPLY-STAGING`;
- `destroy-ephemeral-participants` — keeps Headscale and VPC, removes participant droplets;
- `configure-hosts` — runs Ansible using an inventory, SSH key and Headscale preauth key supplied as environment secrets.

Safeguards:

- required environment approval before the job starts;
- exact confirmation input for any operation other than plan;
- Terraform state in a DigitalOcean Spaces S3 backend, not in the runner workspace;
- `enable_headscale` and `enable_participants` are explicit true only for apply;
- `destroy-ephemeral-participants` sets only `enable_participants=false`, preserving Headscale's `prevent_destroy` protection;
- all cloud/Ansible secrets are environment secrets and are never committed;
- no DigitalOcean resource is provisioned by CI on a pull request.

**Limitations:** the staging workflow and its remote backend, Ansible inventory, preauth key and Headscale join are **UNVERIFIED** because no paid resource was applied. The inventory and preauth key must be generated/entered by an operator; preauth key automation is not implemented. Applying requires explicit human approval and credentials. See [INFRASTRUCTURE.md](INFRASTRUCTURE.md).

## Branch and environment protections

The repository uses a feature branch and a pull request; direct work on `main` is not part of this build. Before merging, the following repository settings should be active (and are configured via the GitHub API for this project):

- `main` protected: pull request required; force pushes and deletion blocked; required status checks are the seven CI jobs above;
- required reviewers for the `staging` environment;
- Actions default token permissions restricted to read;
- secret scanning and push protection enabled (public repository), plus Dependabot security updates.

The exact required check names are the human-readable job names shown in `ci.yml`. The PR must be green before merge.

## Local equivalent commands

```bash
./scripts/test/all.sh
.venv/bin/ruff check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
.venv/bin/ruff format --check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
.venv/bin/python scripts/verify/iso_schemas.py
.venv/bin/python scripts/verify/check-ui-javascript.py
./scripts/verify/environment.sh
# optional Blockscout checks (requires the local Blockscout stack):
# .venv/bin/python scripts/verify/blockscout-smoke.py
scripts/deploy/local-blockscout.sh validate

cd integrations/chain-bridge
npm ci --no-audit --no-fund
npm run build
npm audit --omit=dev --audit-level=high
```

Nix:

```bash
nix flake check
nix develop --command ./scripts/test/all.sh
nix develop --command ./scripts/verify/environment.sh
```

Real-chain verification is intentionally separate:

```bash
cd integrations/chain-bridge && npm run build && node dist/server.js
# in another terminal, with the local devnet running:
AGORA_TOKEN_ADAPTER=paladin AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/real-chain-smoke.py

# read-only explorer/topology verification against the same chain:
AGORA_TOKEN_ADAPTER=paladin AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/explorer-topology-smoke.py
```

The first script requires a Kubernetes cluster, real chain contracts, the bridge and a fresh state. The explorer smoke copies the existing database before use and is read-only. Recorded evidence is in [evidence/real-chain-verification.json](../evidence/real-chain-verification.json) and [evidence/explorer-topology-verification.json](../evidence/explorer-topology-verification.json). Blockscout image builds and chain indexing are intentionally not CI jobs; only configuration and proxy syntax are validated. See [BLOCKSCOUT.md](BLOCKSCOUT.md).

## Pull request and merge discipline

- Work is done on `feat/...` branches.
- Changes land through pull requests; no direct pushes to `main`.
- Force-pushing is not used.
- Required checks must pass before merge.
- Release tags are explicit.
- Staging operations require environment approval and confirmation.

## Failure handling

- A mandatory job failure blocks merge because it is a required check.
- Container build is skipped if mandatory lint/test jobs fail.
- The Nix check may take a long time on a cold cache; its 75-minute timeout is intentional.
- A failed real-chain run is not converted into a passing unit test; it blocks the evidence claim until rerun or explicitly recorded as failed.
- Any reconciliation finding or unauthorized cross-group read is treated as an investigation item, not masked.
