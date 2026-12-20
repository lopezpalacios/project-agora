# Explorer and live platform map

The control plane includes two read-only browser views that are separate from the operational dashboard:

- **Explorer** at [http://127.0.0.1:8000/explorer](http://127.0.0.1:8000/explorer) searches payments, EAS attestations, token operations, ISO 20022 messages, accounts and legal issuers, and drills into the underlying records.
- **Platform map** at [http://127.0.0.1:8000/platform](http://127.0.0.1:8000/platform) renders live logical topology: bridge and adapter status, Besu node checks, legal-issuer token contracts, participant accounts and evidence schemas. It refreshes every 20 seconds while the tab is visible.

Both pages are static HTML shells. No payment, evidence, token address or chain data is embedded in the HTML. The browser fetches data from read-only JSON endpoints using the operator's bearer token. Both pages require an actor with `audit.read` or `reconciliation.run`; corporates keep their existing, narrower `/payments/{id}` views. Tokens are held in `sessionStorage` for the browser tab and are not persisted in page source.

The simulated adapter, real-chain adapter and EAS backends all feed the same views. The explorer does not invent a separate index: it queries the same SQLite control-plane state, and the platform map reads token/EAS/node metadata through the chain bridge.

## Explorer

### Search

`GET /explorer/search?q=<term>&limit=<1..100>` returns grouped, bounded results (default limit 25 per group). The term must contain at least two characters. It searches:

- payment ID, transaction ID, correlation ID, payment reference and the full payment record;
- token-operation ID, correlation ID, adapter transaction hash (`external_ref`), issuer, account and bridge metadata;
- EAS UID, schema, transaction ID and payload;
- ISO 20022 record ID, message ID, message type, status, transaction and XML payload;
- account ID, participant ID and legal-issuer ID;
- legal-issuer ID, currency, booking centre and notary identity.

A single search term can return more than one representation of the same event. For example, an EAS UID resolves the attestation and the payment whose evidence chain includes it. Search is a local audit convenience, not a chain indexer: block and transaction lookup by arbitrary hash is the job of the optional Blockscout explorer (see [BLOCKSCOUT.md](BLOCKSCOUT.md)).

### Payment drill-down

`GET /explorer/payments/{payment_id}` aggregates:

- the payment summary and instruction;
- the ordered state-event timeline with per-event JSON data;
- stored EAS attestations and the payment's evidence-chain references, with an on-demand **Verify now** action;
- token operations sharing the payment's correlation ID;
- FX quote, atomic PvP handle/prepare payload and compliance decision when present;
- booking confirmations and bank journals;
- the latest reconciliation run and findings;
- raw payment metadata.

Evidence verification calls the configured backend. In local simulation it verifies the mirrored record; with EAS it calls the real bridge verification path, including the bridge's revocation and expiry checks. A missing or failed external verification is shown as an error, not converted into a valid result.

### Other drill-downs

- `GET /explorer/evidence/{uid}` returns the stored attestation, decoded EAS fields and the live verification result.
- `GET /explorer/token-operations/{operation_id}` returns the operation, related bank journals, the bridge metadata and a link to the related payment when one exists.
- `GET /explorer/iso/{record_id}` returns the stored message, original XML, validation details, lifecycle state and correlated messages.

Accounts and legal issuers appear in search results with their current control-plane state, but this pass does not add separate account/issuer detail endpoints. Account and token details are inspectable in the platform map.

## Platform map

`GET /platform/topology` returns a server-assembled snapshot containing:

- adapter mode, health, network ID and atomic-PvP capability;
- chain-bridge health and adapter version report;
- node checks from the bridge's `/network/status` route;
- legal issuers with Noto token name, symbol, deployed address, supply and account counts;
- participants and accounts with control-plane booked-deposit balances;
- EAS mode, contract addresses, schema registry and registered schema UIDs;
- Pente group count, signed-oracle metadata, payment/token-operation counts and the latest reconciliation status.

The page is a **logical** topology. Links in the account graph show configured account relationships, not payment events or fund flows. In real mode, each node row is produced by calling Besu JSON-RPC `eth_chainId` and `eth_blockNumber`; that is a reachability check, not consensus-health, disk, mempool or Prometheus telemetry. The bridge probes `node1`, `node2` and `node3` by default. `AGORA_BRIDGE_STATUS_NODES` can change that allow-list; node 4 is the unverified future split topology, not part of the working lab.

The account graph and its selectable detail panel are backed by an always-visible accessible table of the same participant/issuer accounts. A legend and table provide the relationships without requiring hover. The graph supports keyboard focus and Enter/Space selection. All values are inserted with `textContent`; user/data strings are not treated as HTML.

### Block explorer links

When `AGORA_BLOCKSCOUT_URL` is set (for example, `http://127.0.0.1:4000`), transaction hashes and token/EAS addresses in the explorer and platform map link to that explorer. If it is not set, hashes render as text. The Agora service does not require Blockscout to be running. See [BLOCKSCOUT.md](BLOCKSCOUT.md) for the optional deployment and its limits.

## API summary

All JSON endpoints below require `Authorization: Bearer <token>` with `audit.read` or `reconciliation.run`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/explorer` | Explorer HTML shell (public, no data) |
| GET | `/platform` | Platform-map HTML shell (public, no data) |
| GET | `/explorer/search?q=&limit=` | Grouped cross-record search |
| GET | `/explorer/payments/{payment_id}` | Payment evidence/booking aggregate |
| GET | `/explorer/evidence/{uid}` | Attestation plus verification |
| GET | `/explorer/token-operations/{operation_id}` | Token operation detail |
| GET | `/explorer/iso/{record_id}` | ISO 20022 message detail |
| GET | `/platform/topology` | Live logical topology snapshot |

Discovery links are also returned by `GET /`. The public dashboard shell links to both views.

## Verification

- Python tests in [tests/test_explorer.py](../tests/test_explorer.py) cover role checks, search groups, payment/evidence/token/ISO detail, FX quote/PvP aggregation, simulated topology and bridge/adapter metadata pass-through.
- `scripts/verify/explorer-topology-smoke.py` performs a read-only run against the local real chain. It copies the SQLite database before issuing its own audit token, searches for an existing payment, verifies a real EAS record and assembles the topology. Its output is [evidence/explorer-topology-verification.json](../evidence/explorer-topology-verification.json).
- The browser shell was exercised locally in headless Chromium against the real-chain adapter, including search, payment drill-down, live EAS verification and graph-node selection. A second run with `AGORA_BLOCKSCOUT_URL` set confirmed transaction/address links to the live local Blockscout instance. That browser interaction is an operational check, not a CI job. The 20-second poll is implemented but was not observed in that check.

## Boundaries

- This is not a block explorer, consensus monitor or private-transaction viewer. Pente private state is not surfaced publicly; Blockscout's public-chain index covers public EVM state only.
- Evidence, chain inclusion, accounting booking, booking-centre finality and legal discharge remain distinct. A green UI badge is not legal finality.
- Access roles are local PoC bearer roles. There is no production IAM, rate limiting or audit of read views beyond the existing local design.
- The pages use synthetic identifiers and no production data.
