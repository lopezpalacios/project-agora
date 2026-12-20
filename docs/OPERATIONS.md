# Operations guide

This guide covers the local proof-of-concept environments. It does not authorize any operation against real money, customer data, production systems or paid cloud resources. See [CI_CD.md](CI_CD.md) and [INFRASTRUCTURE.md](INFRASTRUCTURE.md) for the guarded staging path.

## Modes

| Mode | Token layer | Evidence layer | Requirements |
| --- | --- | --- | --- |
| Simulated default | Deterministic in-process Noto simulation | Deterministic local evidence | Python dependencies only |
| Real local chain | Paladin Noto through the Node chain bridge | EAS through the chain bridge | OrbStack Kubernetes, Paladin devnet, bridge |
| Real chain, simulated evidence | Paladin Noto | Local evidence | Devnet and bridge; useful for chain-only debugging |
| Staging | Proposed; not applied in this build | On-chain EAS as configured | Approved GitHub environment and credentials |

The default when the environment variables are unset is simulated simulation/testing. Do not point real configurations at production chains without a separate security review.

## Simulated local run

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
./scripts/test/all.sh
.venv/bin/python -m agora.cli demo
.venv/bin/python -m agora.cli serve
```

- Use the global option `--db /path/to/file.db` before the subcommand to choose the SQLite file, for example `.venv/bin/python -m agora.cli --db .runtime/demo.db serve`. The default is the CLI's local path.
- Use `token issue <actor>` to create a bearer token. Tokens are shown once.
- The API binds to loopback by default.
- Stop the server with Ctrl-C.

### Dashboard

```bash
./scripts/snapshot/dashboard.sh out/dashboard.html
```

The shell is available at `/dashboard` while serving. `/dashboard/data` requires bearer credentials carrying the `audit.read` or `reconciliation.run` role.

### Explorer and platform map

While the API is serving, create an audit token and open the read-only views:

```bash
.venv/bin/python -m agora.cli token issue ACT-AUDITOR
# http://127.0.0.1:8000/explorer
# http://127.0.0.1:8000/platform
```

Both pages are public HTML shells that request data with the bearer token. Use an actor with `audit.read` or `reconciliation.run`. The explorer searches payments, EAS attestations, token operations, ISO messages, accounts and legal issuers. The platform map is a 20-second poll of `/platform/topology`, not a streaming service. Its chain-node rows come from the bridge's `/network/status` JSON-RPC checks. The bridge allow-list defaults to `node1,node2,node3`; change `AGORA_BRIDGE_STATUS_NODES` only for a different lab topology. See [EXPLORER.md](EXPLORER.md) for endpoints and limitations and [BLOCKSCOUT.md](BLOCKSCOUT.md) for the optional public-chain explorer.

To add external block-explorer links, set `AGORA_BLOCKSCOUT_URL=http://127.0.0.1:4000` in the API's environment and restart it. Links are omitted when the variable is empty.

## Local real chain (OrbStack Kubernetes)

### Start

```bash
kubectl config use-context orbstack
./scripts/deploy/local-orbstack-up.sh
```

The script:

1. requires the `orbstack` Kubernetes context;
2. pulls pinned images into the host cache used by OrbStack Kubernetes;
3. installs Helm CRDs, cert-manager, the Paladin operator/chart and the local values from [network/paladin/values-local.yaml](../network/paladin/values-local.yaml);
4. waits for three node registrations and all system-contract deployments;
5. pauses the operator and relaxes the JVM liveness probes to avoid local boot loops;
6. waits for the devnet to become ready again.

**Important:** pausing the operator is a local workaround for upstream's hard-coded one-second `pidof java` probe under 8 GB resource pressure. It is not a production lifecycle policy. A future Helm upgrade may restore the operator; re-check the state after upgrades.

### Bridge

```bash
cd integrations/chain-bridge
npm ci
npm run build
node dist/server.js
```

The bridge binds `127.0.0.1:31900` by default. Set `AGORA_BRIDGE_TOKEN` to require the `x-agora-bridge-token` header. The token must match in the Python app's `AGORA_BRIDGE_TOKEN` when set. Never publish an unauthenticated bridge on a shared network.

Read-only diagnostic routes include `GET /health`, `GET /network/status` (JSON-RPC `eth_chainId`/`eth_blockNumber` for the allow-listed nodes), `GET /eas/status` and `GET /pente/groups`. `GET /network/status` defaults to `node1,node2,node3` through `AGORA_BRIDGE_STATUS_NODES`; it does not include node 4. These checks are logical reachability probes and should not be interpreted as consensus or full node-health monitoring.

The bridge persists token/EAS addresses and PvP/Pente state in `network/.runtime/chain-bridge-state.json` by default. Pente group handles are also cached in memory; a bridge restart loses the in-memory handle even though the privacy group and contract survive on-chain. The current Pente API is therefore best treated as a demonstration.

### Real application run

```bash
AGORA_TOKEN_ADAPTER=paladin \
AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/real-chain-smoke.py
```

The smoke script intentionally requires a fresh chain and a fresh app database: it checks that Noto supply is zero before issuing deposits. On an already-used local chain, capture the existing evidence and then reset the lab to repeat:

```bash
./scripts/deploy/local-orbstack-down.sh
./scripts/deploy/local-orbstack-up.sh
```

Do not run a real-chain smoke test concurrently with another test using the same bridge/lab.

### Adapter smoke tests

With the devnet and bridge running:

```bash
.venv/bin/python scripts/verify/real-adapters-smoke.py
```

This exercises EAS chronological lifecycle (valid → revoked; valid → expired) and Pente member/outsider access. It is recorded in `evidence/real-adapters-smoke.json`. It deploys a new Pente group but no new token contracts. It is safe to repeat on a devnet; it does not delete existing contracts.

### Explorer and topology real-chain check

With the devnet and bridge running, and after at least one real application payment exists:

```bash
AGORA_TOKEN_ADAPTER=paladin \
AGORA_EVIDENCE_BACKEND=eas \
AGORA_BRIDGE_URL=http://127.0.0.1:31900 \
.venv/bin/python scripts/verify/explorer-topology-smoke.py
```

The script copies the application database to a temporary directory, issues its audit token there, searches an existing payment, verifies a real EAS attestation, and assembles the topology. It does not mutate the original database or the chain. The result is written to `evidence/explorer-topology-verification.json`.

### Optional Blockscout

Blockscout is not required for any Agora view or test. The optional pinned-source stack is documented in [BLOCKSCOUT.md](BLOCKSCOUT.md). Start it after the chain is running:

```bash
scripts/deploy/local-blockscout.sh up
# http://127.0.0.1:4000

# After it is healthy:
.venv/bin/python scripts/verify/blockscout-smoke.py
```

It uses loopback port 4000, builds current pinned backend/frontend sources because current official images are not published, and runs Besu reduced mode because this lab has no TRACE API and is not an archive node. The first source build is resource-intensive on the 8 GB Docker VM. Use `status`, `logs` and `down` for lifecycle; CI validates Compose and the nginx config but does not build Blockscout images. A local source build and healthy index were verified on 2026-12-20; the Agora Noto token lookup is not represented in Blockscout's public token catalog. See [BLOCKSCOUT.md](BLOCKSCOUT.md).

## Nix

```bash
nix develop
./scripts/test/all.sh
./scripts/verify/environment.sh
nix flake check
```

The dev shell provides Python and pinned package dependencies, Node 24, Kubernetes/Helm tooling, Terraform, shellcheck and test tools. Ansible is installed and validated in the infrastructure CI job rather than in the Nix shell because the nixpkgs Ansible wrapper exports a conflicting Python 3.14 path. The flake disables upstream tests only for FastAPI and Pydantic, whose test inputs pull unrelated heavy closures and an upstream test failure; library sources are unmodified and Agora's own tests still run. This is disclosed in [BUILD_STATUS.md](BUILD_STATUS.md).

## Stopping the local lab

```bash
scripts/deploy/local-blockscout.sh down   # optional, if started
./scripts/deploy/local-orbstack-down.sh
```

This removes only the local `paladin` Helm release and namespace on the `orbstack` Kubernetes context. It does not delete the Docker/OrbStack application, cert-manager, cloud resources or Headscale. It is destructive to the local chain and local chain data. Do not run it with a cloud context selected.

## Diagnostics

```bash
kubectl -n paladin get pods
kubectl -n paladin get scd
kubectl -n paladin get reg
kubectl -n paladin get events --sort-by=.lastTimestamp | tail -30
curl -fsS http://127.0.0.1:31900/health
curl -fsS http://127.0.0.1:31900/network/status
kubectl -n paladin logs besu-node1-0 --tail=100
kubectl -n paladin logs paladin-node1-0 -c paladin --tail=100
```

Common failures:

- **Bridge reports `ECONNREFUSED 127.0.0.1:31545`:** the Besu/Paladin pods are not ready or the NodePorts are not forwarding. The lab has paused the operator; wait for pod readiness, inspect logs, and ensure the current context is `orbstack`.
- **Pods boot-loop with liveness probe failures:** check whether the operator was resumed or a Helm upgrade reset the probes. Re-apply the local tolerant-probe workaround or run the local up script again.
- **Platform map reports degraded or unknown nodes:** check `/network/status`, the bridge logs and node allow-list. The explorer/API still work; the node checks are not a replacement for Kubernetes diagnostics.
- **Explorer token rejected:** use an actor with `audit.read` or `reconciliation.run`. A corporate-only token is intentionally rejected.
- **Real smoke fails with supply already present:** the chain is not fresh. Do not bypass the check to manufacture a passing test; reset the local lab or adjust the test to a new environment.
- **EAS attestation found but verify says revoked/expired:** correct behaviour. Inspect the evidence record and dates.
- **Pente read from an outsider succeeds:** stop; this would be a real finding. Check that the identity is not a group member and inspect the bridge group record.

## Guarded staging operations

The staging workflow is manual and protected. It is not used for local runs. It requires:

- GitHub Environment `staging` with required reviewers;
- repository/environment variables for Terraform state bucket, region, SSH fingerprints and admin CIDRs;
- secrets for DigitalOcean, Spaces access and Ansible/preauth keys;
- explicit `APPLY-STAGING` confirmation for any non-plan operation.

Any `apply`, `destroy-ephemeral-participants` or `configure-hosts` operation can create or destroy paid infrastructure. Do not run it unless the user/custodian has approved the exact environment and day. The CI on pull requests never triggers it. See [CI_CD.md](CI_CD.md) and [INFRASTRUCTURE.md](INFRASTRUCTURE.md) for the required settings.

## Safety rules for operators

- Never use real customer data, real account numbers or real funds.
- Never commit `.env`, keys, Terraform state, bridge state or API tokens.
- Keep the bridge and API on loopback or a private network; never publish them openly.
- Capture relevant logs and evidence before destroying a lab.
- Treat every reconciliation finding as an incident to investigate, not something to silence.
