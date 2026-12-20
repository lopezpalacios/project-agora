# Optional local Blockscout explorer

The in-platform [explorer and platform map](EXPLORER.md) are the primary audit views for payment, token-operation, evidence and reconciliation records. Blockscout is an optional third-party block explorer for the same local Besu devnet. It is not required by the API, the platform map, the tests or the real-chain flow.

> **Purpose:** public-EVM block, transaction, address, token and contract inspection on the local devnet. **Not** the system of record for Agora payments, EAS/Pente privacy data, booking or finality.

## Status

Blockscout is optional and local-only. Its Compose file, pinned environment files and nginx proxy are validated in CI. The upstream project does not currently publish a current official all-in-one image, so the run script builds the pinned source tags on the local machine. **Local status: the pinned backend/frontend source builds completed and the stack is running on the 8 GB Docker VM (2026-12-20). The block/transaction index, UI, API health and contract page were verified; Noto token-catalog metadata is incomplete in this reduced, non-archive setup. Details are recorded at the end of this page.**

## Current source pins

The run script clones and verifies these exact tags:

| Component | Tag | Commit |
| --- | --- | --- |
| Blockscout backend | `v12.2.0` | `3326adfa878e0b929e85bea4e052c4ab1084cd46` |
| Blockscout frontend | `v2.14.0` | `f906dfa9f701761b4f38e5b54d3391612e2e41a9` |

Supporting images are pinned in [infrastructure/blockscout/docker-compose.yml](../infrastructure/blockscout/docker-compose.yml):

- `postgres:17.12` (index digest);
- `redis:8.12.2-alpine` (index digest);
- `nginx:1.30.9-alpine` (index digest).

The checkouts and generated secrets are kept outside the repository, in `~/Library/Caches/project-agora-blockscout` on macOS or `${XDG_CACHE_HOME:-~/.cache}/project-agora-blockscout` on Linux. Set `BLOCKSCOUT_CACHE_DIR` to override. The frontend runs as the upstream non-root user. Only nginx is published, bound to `127.0.0.1:4000`.

Why source builds? At the time of writing, the public Blockscout GHCR packages resolve to pre-security-fix releases, while current releases are published to private registries. The upstream security advisory says v10 and earlier are no longer safe to run. This deployment does not silently pull the stale public images. Blockscout's software licence allows self-hosting your own chain and requires retaining its attribution; the frontend branding/attribution is unchanged.

## Start, verify and stop

Start the local chain and bridge first (`scripts/deploy/local-orbstack-up.sh` and the chain bridge described in [OPERATIONS.md](OPERATIONS.md)). Then:

```bash
scripts/deploy/local-blockscout.sh up
scripts/deploy/local-blockscout.sh status
curl -fsS http://127.0.0.1:4000/api/health/liveness
curl -sS -w '\nHTTP %{http_code}\n' http://127.0.0.1:4000/api/health
curl -fsS 'http://127.0.0.1:4000/api/v2/blocks?type=block&page=1&page_size=1'
```

Open **`http://127.0.0.1:4000/`**. Use `127.0.0.1`, not `localhost`, so the browser, frontend env and API host stay on one origin. The first backend start runs its database migrations, then the indexer catches up from the local Besu node.

```bash
scripts/deploy/local-blockscout.sh logs    # follow backend/frontend/proxy logs
scripts/deploy/local-blockscout.sh down    # stop the optional stack
scripts/deploy/local-blockscout.sh validate  # Compose config check only
```

`scripts/deploy/local-blockscout.sh` performs an `eth_chainId` preflight against `http://127.0.0.1:31545` before starting. `scripts/deploy/local-orbstack-up.sh` provides that Besu host port. The container's backend env uses `host.docker.internal:31545` as documented in [backend.env](../infrastructure/blockscout/backend.env). If you use a different RPC endpoint, change both that backend env value and the `AGORA_BLOCKSCOUT_RPC` preflight override.

To link Agora's explorer and platform map to this Blockscout instance, set `AGORA_BLOCKSCOUT_URL=http://127.0.0.1:4000` in the environment used by the Python API. Restart the API so the new environment is read. Without that variable, the pages leave hashes as plain text.

To reset the explorer index and reindex from block 1 (this deletes only the Blockscout project volumes; it requires explicit confirmation):

```bash
BLOCKSCOUT_CONFIRM_RESET=1 scripts/deploy/local-blockscout.sh reset
```

Do not run this against any non-local project name.

## What this local deployment deliberately disables

The local Besu 25.8.0 node does not enable the `TRACE` API, and it is not an archive node (state retention in this lab is short). Blockscout's Besu adapter calls `trace_block`/`trace_transaction` for internal transactions, so the stack runs in reduced mode:

- no internal transactions;
- no block rewards;
- no pending transactions;
- no archival native/token balance history;
- no WebSocket subscription; HTTP polling only;
- no contract verification, visualizer, sig-provider, stats, user-ops indexer, NFT media handler or account service.

Blocks, receipts, logs, token transfers, contract/address pages and search remain available. The backend uses `ETHEREUM_JSONRPC_VARIANT=besu`, `CHAIN_ID=1337`, and `ETHEREUM_JSONRPC_HTTP_URL=http://host.docker.internal:31545`. `ETHEREUM_JSONRPC_TRACE_URL` and `ETHEREUM_JSONRPC_WS_URL` are deliberately unset.

The chain is a private devnet with the native gas token configured as Ether/18 decimals for Blockscout display; that is a display choice, not a claim that the devnet uses a real ETH asset.

## Privacy and evidence boundary

- Blockscout indexes public EVM state only. It can show Noto token contracts, token transfers and public EAS transactions. It cannot see Pente private state or the contents of Agora's private compliance logic.
- EAS payloads on-chain contain hashed synthetic transaction references, not raw customer data. The Agora explorer mirrors attestations and can verify them through the bridge.
- Payment state, booking confirmations, bank journals, fund units, compliance decisions and reconciliation findings are in the Agora control plane, not in Blockscout.
- A transaction shown in Blockscout is chain inclusion, not accounting booking, booking-centre finality or legal discharge.

## Resource constraints and verification boundary

The upstream minimum for a local deployment is around 8 GB RAM, and the source builds are substantially heavier than the running stack. The frontend Dockerfile sets a large Node heap allowance; the backend compiles an Elixir release. On this 8 GB Docker VM the local chain already consumes memory. `scripts/deploy/local-blockscout.sh` builds backend and frontend serially to reduce peak use. If a build fails for memory, free local lab resources or run it on a larger machine; the committed Compose/nginx configuration remains validatable without building.

CI validates:

- `docker compose -f infrastructure/blockscout/docker-compose.yml config --quiet`;
- `nginx -t` with the committed proxy config (hostnames mapped locally for the syntax check).

CI does **not** build the Blockscout images or index the chain. That keeps pull-request CI within its time and memory budgets and avoids weakening the normal security gate.

## Local execution record (2026-12-20, local OrbStack Docker VM)

- **Command:** `scripts/deploy/local-blockscout.sh up` built the pinned source tags and started the stack. The backend image (v12.2.0) and frontend image (v2.14.0) built successfully; DB, Redis, backend, frontend and proxy are running, with only `127.0.0.1:4000` published.
- **Health:** `/api/health/liveness` and `/api/health/readiness` returned `OK`; `/api/health` reported `healthy: true`.
- **UI:** `GET /` returned HTTP 200 and included both Blockscout and the configured Project Agora Devnet name.
- **Index:** the public API latest block was **776** and the Besu `eth_blockNumber` was **776** at check time (lag 0). `/api/v2/stats` reported 776 blocks, 111 transactions and 77 addresses.
- **Known transaction:** Noto transfer `0xb1c2eef204b245886891778ad135d1f37005dd88ee8725d353ea3d12eff58741` was found at block 53 with status `ok` and transaction type `contract_call`.
- **Contract page:** EAS contract `0xf044172996c176ac6a42851c78c74c598d1569f0` was returned as a contract (`is_contract: true`), with logs and creation status `success`; it is not source-verified.
- **Token catalog:** `/api/v2/tokens/0xe4f45f50e9603e8730e8ddd31b2b8be12ea2c637` (the Noto EUR token) returned HTTP 404. Public ERC-20 token detection does not represent Noto's private-token semantics in this mode; the Agora explorer remains the authoritative token view.
- **Historical state:** direct Besu `eth_getCode` for the EAS contract returned `null` at blocks 53 and 256, but returned code at block 512 and latest. This confirms the non-archive retention limit. Some Blockscout contract/token metadata that depends on historical state may be incomplete; internal transactions and block rewards are not indexed.
- **Reproduction:** `.venv/bin/python scripts/verify/blockscout-smoke.py --transaction-hash 0xb1c2eef204b245886891778ad135d1f37005dd88ee8725d353ea3d12eff58741 --contract-address 0xf044172996c176ac6a42851c78c74c598d1569f0 --token-address 0xe4f45f50e9603e8730e8ddd31b2b8be12ea2c637` (run while the stack is up).
- **Agora integration:** with `AGORA_BLOCKSCOUT_URL=http://127.0.0.1:4000`, a headless-browser check of the Agora payment detail found six `/tx/` links and the platform map found five `/address/` links, with no browser console errors.
- **Evidence:** [evidence/blockscout-verification.json](../evidence/blockscout-verification.json).

A small runtime fix was needed in the committed Compose file: the Next.js standalone server binds to the value of `HOSTNAME`, which Docker sets to the container hostname. The frontend service now sets `HOSTNAME: "0.0.0.0"` so the proxy and loopback healthcheck can reach port 3000.

This file does not claim that the upstream project or images are production-safe, that internal transactions exist locally, or that the explorer is a substitute for Agora's payment/evidence controls. Blockscout's block and transaction indexing is public-EVM-only. No cloud or customer data is used.


## Upstream references

- [Blockscout backend v12.2.0](https://github.com/blockscout/blockscout/releases/tag/v12.2.0)
- [Blockscout frontend v2.14.0](https://github.com/blockscout/frontend/releases/tag/v2.14.0)
- [Backend/frontend compatibility matrix](https://docs.blockscout.com/setup/requirements/back-front-compatibility-matrix)
- [JSON-RPC / tracing requirements](https://docs.blockscout.com/setup/requirements/node-tracing-json-rpc-requirements)
- [Docker Compose deployment guide](https://docs.blockscout.com/setup/deployment/docker-compose-deployment)
- [Blockscout security upgrade notice](https://www.blog.blockscout.com/its-time-to-upgrade-your-blockscout-explorer/)
- [Blockscout software licence](https://docs.blockscout.com/devs/blockscout-license)
- [Resource requirements](https://docs.blockscout.com/setup/requirements/resource-requirements)
