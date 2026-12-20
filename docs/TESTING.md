# Testing map

**Status:** the Python test suite reports **121 passed, 0 failed, 0 skipped** in the local environment and emits [evidence/test-results.json](../evidence/test-results.json). Separate real-chain verification is recorded in [evidence/real-chain-verification.json](../evidence/real-chain-verification.json) and [evidence/real-adapters-smoke.json](../evidence/real-adapters-smoke.json). Real-chain verification is not part of the automated unit suite.

## Commands

```bash
./scripts/test/all.sh
.venv/bin/ruff check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
.venv/bin/ruff format --check agora tests scripts/verify/real-chain-smoke.py scripts/verify/real-adapters-smoke.py scripts/verify/explorer-topology-smoke.py
./scripts/verify/environment.sh
.venv/bin/python scripts/verify/iso_schemas.py
```

The default test adapters are deterministic simulations. The test fixture creates synthetic legal issuers, accounts and participants, funds deposits, and configures the oracle with signed synthetic observations. `tests/conftest.py` is the single source of those fixtures.

## Requested scenarios to automated tests

The numbers correspond to the 25 requested scenarios. "Verified" means an automated test exercises the behaviour in the simulated environment unless a real-chain evidence row is also shown.

| # | Requested scenario | Automated coverage | Status |
| ---: | --- | --- | --- |
| 1 | EUR deposit issuance | `test_currency_issuance_creates_token_and_bank_liability` (EUR parameter), deposit issuance API/service tests | Verified (simulated), real Noto in chain run |
| 2 | USD deposit issuance | Same parametric test, USD case; real-chain A/B/LP USD issuances | Verified (simulated), real Noto |
| 3 | CHF deposit issuance | Same parametric test, CHF case; real-chain LP CHF issuance | Verified (simulated), real Noto |
| 4 | Deposit redemption | `test_redemption_extinguishes_deposit_and_token_supply`, `test_redemption_cannot_overdraw_either_record`; real-chain burn path covered by implementation/evidence | Verified (simulated); real burn was not part of the recorded business-flow evidence |
| 5 | Corporate EUR same-currency transfer | `test_same_currency_payment_flows_from_token_to_bank_finality`; real-chain `REAL-SAME-CCY-1` | Verified (simulated), verified real Noto |
| 6 | Corporate USD same-currency transfer | `test_corporate_usd_and_chf_payments` | Verified (simulated) |
| 7 | Corporate CHF same-currency transfer | `test_corporate_usd_and_chf_payments` | Verified (simulated) |
| 8 | Cross-booking-centre same-currency payment | `test_cross_booking_centre_same_currency_keeps_eur_issuer_liability`; see the explicit limitation: same-currency legal issuer is still one | Verified as a synthetic routing/participant-centre distinction; independent same-currency legal issuers are not implemented |
| 9 | FX EUR→USD | `test_fx_eur_usd_atomic_pvp`; real-chain `REAL-FX-EUR-USD-1` | Verified (simulated), verified real Noto/Atom |
| 10 | FX USD→CHF | `test_fx_usd_chf_atomic_pvp`; real-chain `REAL-FX-USD-CHF-1` | Verified (simulated), verified real Noto/Atom |
| 11 | Invalid beneficiary | `test_invalid_beneficiary_has_no_deposit_account` | Verified |
| 12 | Insufficient balance | `test_insufficient_balance_is_rejected_before_transfer`, `test_fx_insufficient_liquidity_leaves_source_untouched`, `test_redemption_insufficient_balance_is_rejected` | Verified |
| 13 | Expired FX quote | `test_expired_fx_quote_is_rejected_without_moving_funds`, oracle quote expiry tests | Verified |
| 14 | Duplicate payment | `test_duplicate_payment_does_not_move_funds_twice`, `test_idempotency_key_conflict_is_rejected`, `test_issuance_idempotency_does_not_double_mint` | Verified |
| 15 | Compliance rejection | `test_compliance_rejection_is_auditable_and_does_not_move_funds` | Verified |
| 16 | Invalid EAS evidence | Local: `test_evidence_rejects_raw_markup_and_unknown_previous_reference`, `test_revoked_evidence_invalidates_reconciliation`. Real: EAS verify after revocation/expiry | Verified locally; real EAS lifecycle verified |
| 17 | Expired attestation | `test_attestation_expiry_is_enforced`; real EAS expiry in `real-adapters-smoke.py` | Verified locally and real EAS |
| 18 | Revoked attestation | `test_evidence_revocation_requires_governance_permission` asserts verification is invalid after revocation; real EAS revoke/verify in `real-adapters-smoke.py` | Verified locally and real EAS |
| 19 | One-sided FX settlement failure | `test_fx_failure_has_no_one_sided_finality`; PvP failure/abort tests; real Atom guarantees both legs within its execution | Verified locally. Bank accounting remains a separate transaction, not atomic with chain |
| 20 | Booking record mismatch | `test_missing_booking_confirmation_is_detected`, `test_incorrect_amount_is_detected`, `test_partial_fx_settlement_is_detected` | Verified (detection) |
| 21 | Network interruption | `test_fx_failure_has_no_one_sided_finality` (token failure injection), `test_recovery_after_destination_processing_failure_is_retryable` (simulated cross-network destination outage) | Verified as failure injection/simulation; no real network-partition test on the Besu devnet |
| 22 | Retry and recovery | Cross-network retry test, idempotent invoice/payment retries, test idempotency conflict; `test_duplicate_payment...`. No full process-crash/restart recovery test for the combined chain+SQLite state | Partial: retries and idempotency verified; full crash recovery is a residual gap |
| 23 | Unauthorized issuer action | `test_unauthorized_issuance_actor_is_rejected`, `test_agent_cannot_initiate_for_another_corporate`, finality permission tests, evidence revocation permission test | Verified |
| 24 | Cross-network transaction verification | `test_tampering_and_wrong_network_are_rejected`, `test_nonce_replay_and_message_id_conflict_are_rejected`, `test_source_transaction_proof_must_be_final_and_bound` | Verified in the simulated message harness; **not** settlement or bridging |
| 25 | Noto supply and bank-liability reconciliation | `test_full_reconciliation_matches_after_payment`, `test_supply_mismatch_is_detected`, `test_accounting_mismatch_is_detected`, `test_duplicate_token_operation_is_detected`, `test_revoked_evidence_invalidates_reconciliation`; real-chain reconciliation `MATCHED` with 0 findings | Verified locally; real-chain reconciliation verified against the real bridge/Noto supply |

## Additional coverage beyond the requested list

- **Money:** integer minor-unit arithmetic, sub-cent rejection, float rejection, half-up rounding at minor units.
- **ISO 20022:** 35 tests covering eight official XSDs, malformed XML, wrong namespaces, amount precision, required fields, DOCTYPE/XXE rejection, business rules, all-eight-message correlated ingestion, idempotence, lifecycle and no-network fallback.
- **Oracle/FX:** signed reference rates, market data and NAV separation, outlier rejection, stale-rate refresh, future timestamp rejection, quote corporate binding and acceptance.
- **Reconciliation:** missing confirmations, duplicate token ops, partial FX, wrong amount, rejected transactions, unmatched ops, supply mismatch, delayed confirmations, revoked evidence, ISO lifecycle failure.
- **API:** health unauthenticated, mutation auth required, deposit/payment through API, FX acceptance, dashboard permissions, ISO ingestion/retrieval, unknown token rejection.
- **Explorer and topology:** audit/reconciliation role enforcement; search by payment, transaction, reference, EAS UID, token operation, external reference, account and issuer; ISO search/details; payment evidence/booking/quote/PvP/reconciliation aggregation; simulated topology; bridge token, node-check and EAS metadata pass-through; public HTML shells linked from the dashboard.
- **Funds:** signed NAV, subscriptions/redemptions, unit over-redemption prevention, fund-currency denomination, permission/own-cash-account checks, proof that fund units are not bank deposit tokens.
- **Treasury:** projection/reserve/capacity, participant scoping, API forecast flow.
- **Cross-network:** signed envelopes, delivery idempotence, tamper/wrong-network rejection, expiry, nonce replay, message-ID conflicts, source proof finality, destination outage retry.

## Real-chain verification (manual, evidence recorded)

1. `scripts/verify/real-chain-smoke.py`
   - Requires a running three-node local Paladin/EAS devnet, a fresh chain with zero Noto supply and an empty local control-plane DB.
   - Creates/uses Noto tokens for three legal issuers, issues synthetic deposits, runs same-currency and two FX PvP payments, registers EAS schemas, attaches evidence and runs full reconciliation.
   - Recorded result: 3 Noto issuers, 2 FX PvP settlements, 1 same-currency payment, real EAS attestations, reconciliation `MATCHED`, 0 findings.
2. `scripts/verify/real-adapters-smoke.py`
   - Verifies EAS on-chain attestation, ordinary verify, revoke and verify-after-revoke, short-lived expiry, Pente privacy group member read and node3 outsider denial.
   - This test discovered that EAS `isAttestationValid` alone is insufficient and drove the explicit revocation/expiry checks in the adapters.
3. `scripts/verify/explorer-topology-smoke.py`
   - Copies the local real-chain database, issues its own audit token in the copy, searches an existing payment, verifies a real EAS record and assembles the topology.
   - Recorded result: real EAS valid, three node checks, live token addresses/supplies and no embedded data in the public shells. Output: `evidence/explorer-topology-verification.json`.
   - The explorer and platform browser shells were additionally exercised in a local headless Chromium session; that is not an automated CI test.
4. `scripts/verify/blockscout-smoke.py` (optional)
   - Requires the optional Blockscout stack. Verifies liveness/readiness/API health, UI, block/transaction index and optional transaction/contract/token lookups.
   - Recorded result on 2026-12-20: source build succeeded, UI/API healthy, latest indexed block 776 matched chain head 776, known Noto transfer found at block 53, EAS contract recognized, Noto token lookup returned 404. Output: `evidence/blockscout-verification.json`.

The real tests are not in the default pytest suite because they require a Kubernetes cluster, real chain contracts, a running bridge and wall-clock time. They were executed for this build and their outputs are archived in `evidence/`. They must not be pointed at production or customer systems.

## Failure honesty

- The test suite reports 0 skipped tests in the recorded run.
- No test is marked passed if it was skipped.
- Real-chain checks have separate evidence and are not counted as part of the 121 automated tests.
- The Nix build disables upstream tests for FastAPI and Pydantic only (their test-only inputs pull heavyweight extra closures); that is a build-system workaround, not an Agora test. Agora's 121 tests run in `nix flake check` and the Nix dev shell. See [BUILD_STATUS.md](BUILD_STATUS.md).
