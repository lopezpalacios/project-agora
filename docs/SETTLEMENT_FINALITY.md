# Settlement and finality

**Status:** the finality model is implemented and test-covered. The bank ledger and booking-centre rules are simulated. The chain receipts are real in the recorded local run. Legal payment discharge is **out of scope and never claimed**.

## Five distinct layers

| Layer | What it means here | Implemented? | Legal effect |
| --- | --- | --- | --- |
| 1. Besu/EVM transaction inclusion | A transaction is included in a block and has a receipt | Real local Besu transactions | None beyond chain state |
| 2. Noto receipt / contract state | A mint, burn, transfer or lock/Atom operation has a Noto receipt and on-chain state | Real Noto/Atom in recorded run | None beyond token ledger |
| 3. Bank accounting booking | The legal issuer's synthetic deposit journal is posted and booking confirmations are `BOOKED` | Simulated control-plane accounting | Internal operational step only |
| 4. Booking-centre finality | The configured finality policy marks confirmations `FINAL`; auto or explicit officer | Simulated, configurable auto/manual | Institutional policy, not legal discharge |
| 5. Legal payment discharge | Legal/rules-based determination that an obligation is discharged | **Not implemented** | Not asserted |

The code deliberately keeps these separate. A `TokenReceipt` does not finalise a payment. A `settled` chain transaction does not itself produce a `BOOKED` bank state or a `FINAL` booking-centre confirmation. The finality service lives in [agora/finality.py](../agora/finality.py) and works on the booking confirmations, not on the token receipt.

## Payment states

Common states:

`RECEIVED → VALIDATED → COMPLIANCE_APPROVED → EVIDENCE_ATTESTED`

Same-currency flow:

`→ TOKEN_CONFIRMED → BOOKED → SETTLED`

FX flow:

`→ AWAITING_QUOTE → QUOTE_ACCEPTED → RESERVED → TOKEN_CONFIRMED → BOOKED → SETTLED`

Terminal failure states: `REJECTED`, `FAILED`, `CANCELLED`. Rejections before token movement are distinct from failures after partial progress. The event log records both transitions and the underlying reason. The `READY` enum value exists in the model but is not part of the normal same-currency or FX path in this build.

Tests establish the important separation:

- `test_payment_is_not_settled_by_token_confirmation_alone`: with manual finality, the payment remains `BOOKED` after the token transfer and bank booking; the originator cannot finalise it; another issuer's officer cannot; the correct booking-centre officer can, producing `SETTLED` and final payment evidence.
- `test_same_currency_payment_flows_from_token_to_bank_finality`: token confirmation precedes booking, which precedes settlement.
- `test_manual_finality_can_hold_a_deposit_at_booked`: a deposit issuance can remain at `BOOKED` until an authorised issuer officer finalises it.
- `test_payment_is_not_settled_by_token_confirmation_alone` also proves final payment evidence is attached only after finality.

## Booking confirmations

Each journal produces two confirmations (debit and credit) with:

- payment/transaction ID and correlation ID;
- deterministic leg ID and journal ID;
- booking-centre ID and legal-issuer ID;
- currency and exact minor-unit amount;
- direction (`DEBIT`/`CREDIT`);
- account code;
- ledger entry hash;
- booking reference;
- confirmation timestamp;
- settlement status (`BOOKED` or `FINAL`);
- evidence reference.

Confirmations are grouped by transaction ID. Payment and deposit APIs refresh them after finality so a response cannot silently present stale `BOOKED` status. The confirmation chain is reproduced by `reconstruct_confirmation`.

## Auto versus manual finality

`auto_finality` is a legal-issuer configuration flag. If true, the payment or deposit path invokes finality automatically after booking. If false, confirmations remain `BOOKED` until an actor with permission `finality.finalize:<issuer>` finalises the transaction. The service logs the acting identity and evidence reference.

The local configuration enables auto finality by default. Tests switch it off to exercise the manual path, including negative permission cases. The `legal_discharge` field in issuer policy is explicitly `NOT_ASSESSED_IN_POC`.

## Noto/Atom PvP and atomicity boundaries

The real FX path uses two Noto legs and the official Paladin Atom flow. On the shared ledger:

1. Both legs are locked.
2. A prepare step builds the unlock calls.
3. An Atom is created containing both unlock calls.
4. Locks are delegated.
5. The Atom executes once; both unlock calls succeed or the whole execute reverts.

The recorded real chain run executed EUR→USD and USD→CHF PvP with the bridge and achieved `SETTLED` with `MATCHED` reconciliation. Token transaction hashes are in [evidence/real-chain-verification.json](../evidence/real-chain-verification.json).

The atomic unit is the **Atom execution**. It does not cover:

- the SQLite bank journal transaction;
- EAS attestation writes;
- API response delivery;
- external legal or payment-rail effects.

Those are separate operations and are reconciled, not magically attached to the EVM transaction.

### Failure semantics

- If Noto PvP fails before commit, the token adapter and saga do not finalise either leg. The test `test_fx_failure_has_no_one_sided_finality` injects a token failure and asserts balances and bank liabilities are unchanged and no one-sided settlement is recorded.
- If PvP fails during prepare/commit and the adapter exposes an abort, the bridge can abort the handle. The real adapter records lock/prepare/commit/abort state.
- If a failure happens after a successful token commit but before bank posting, the token ledger can be ahead of the bank ledger. The control plane records failure; reconciliation identifies the mismatch. There is no distributed transaction between SQLite and Besu.
- An already-used or expired quote is rejected. Restarting a process cannot bypass the quote expiry check.

## Why insurance and reserves are not modelled

No central-bank money, collateral pool, guarantee fund, insolvency regime or resolution plan is represented. The PoC does not claim that a token holder is protected by deposit insurance, that a fund unit is a deposit, or that a partial ledger mismatch would be legally resolved in any particular way. These are policy and legal design questions for a production system.

## Cross-network distinction

The message harness in [agora/cross_network.py](../agora/cross_network.py) can exchange signed envelopes and receipts between two simulated network contexts. It is not a settlement system. In particular, it does not prove that both networks' cash legs occur, cannot roll back one network, and is not connected to finality or booking-centre accounting. A future cross-network finality design needs an explicit failure and recovery protocol, legal analysis and an operational playbook. None of that is represented as complete today.

## Formal statement of the limit

For this PoC, the strongest statement supported by evidence is:

> On a local shared ledger, real Paladin Noto and Atom executed both token legs atomically; the control plane recorded separate bank journals and applied a simulated booking-centre finality policy; reconciliation matched the token supply and bank liability records. No legal discharge was assessed.

The statement does **not** imply the same for multiple ledgers, multiple legal entities with independent books, real central-bank money, or any production system.
