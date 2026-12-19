# Financial model and accounting

**Status:** synthetic proof-of-concept model. The monetary arithmetic is exact and test-covered. The accounting policy, legal entities, liquidity provider, fund and oracle data are simulated.

## Instruments and issuers

| Instrument | Legal issuer | Representation | Meaning |
| --- | --- | --- | --- |
| EUR deposit | `LE-EUR-BC` | Noto token, 2 decimal places | A synthetic EUR deposit liability of the EUR booking centre |
| USD deposit | `LE-USD-BC` | Noto token, 2 decimal places | A synthetic USD deposit liability of the USD booking centre |
| CHF deposit | `LE-CHF-BC` | Noto token, 2 decimal places | A synthetic CHF deposit liability of the CHF booking centre |
| MMF units | `FUND-AM` fund | Internal SQLite unit position | A synthetic fund liability; **not** a Noto deposit token |
| FX quote | Synthetic `FX-LP` | SQLite quote plus signed oracle observation | A synthetic, expiring liquidity commitment |

Each legal issuer is a separate booking centre and owns exactly one Noto token contract in the real-chain configuration. The PoC preserves that ownership boundary in the control plane: transfers between accounts can only occur within the same legal issuer. A cross-currency payment is two issuer-specific transfers joined by the payment saga and, on the shared ledger, by an atomic Noto PvP.

The `SETTLEMENT-ASSET` account is a synthetic funding/settlement contra-account. It is not a central-bank reserve account, a nostro account or a real cash ledger. A production design would connect issuance and redemption to actual funding sources, correspondent arrangements and central-bank money.

## Issuance and redemption

For an issuance of amount `A` at legal issuer `LE` into account `D`:

| Leg | Debit | Credit |
| --- | --- | --- |
| Noto mint | `SETTLEMENT-ASSET:LE` | `DEPOSIT:D` |
| Noto token | Noto mint to the holder's token address | — |

For a redemption from account `D`:

| Leg | Debit | Credit |
| --- | --- | --- |
| Noto burn | `DEPOSIT:D` | `SETTLEMENT-ASSET:LE` |
| Noto token | Noto burn from the holder's token address | — |

The control plane creates journal entries and booking confirmations *after* the token adapter returns a receipt. This ordering means a network failure can leave a token operation without an accounting entry; reconciliation flags the difference. The system does not pretend that the bank ledger and the token contract commit atomically.

## Same-currency payments

A same-currency payment from account `S` to account `D` at legal issuer `LE` is one internal transfer:

```text
Dr DEPOSIT:S   A
Cr DEPOSIT:D   A
```

It is recorded as a `PAYMENT` journal with an external reference to the Noto transaction. Both legs belong to the same legal issuer.

The synthetic `CROSS_BOOKING_CENTRE_SAME_CURRENCY` flow is modelled by the participants' *primary booking centre*: the originator and beneficiary have different primary centres, while the currency's legal deposit issuer is still the single issuer for that currency (`LE-EUR-BC` in the tested EUR case). Both accounts therefore remain liabilities of the same legal issuer. This demonstrates routing across booking-centre relationships, not settlement between two independent same-currency legal issuers. A true inter-booking-centre, same-currency settlement between two separate legal entities is **not implemented** and would require a different liability/settlement design. It is listed as a limitation in [BUILD_STATUS.md](BUILD_STATUS.md).

## FX conversion and PvP

An FX instruction from currency `X` to currency `Y` uses:

- the source legal issuer `LE-X`;
- the delivery legal issuer `LE-Y`;
- the originating corporate's source account;
- the liquidity provider's X account and Y account;
- the beneficiary's Y account;
- a single FX quote.

The executed two-leg transfer is:

| Booking centre | Debit | Credit | Amount |
| --- | --- | --- | --- |
| `LE-X` | Corporate source account in X | FX-LP account in X | Source amount |
| `LE-Y` | FX-LP account in Y | Beneficiary account in Y | Delivery amount |

On the chain, provided both token contracts are Noto tokens sharing a Noto factory/domain, the two token legs are executed through the official Paladin `Atom`/`AtomFactory` flow. The locker/preparer sequence locks both legs, an Atom is created containing both unlock calls, and execution completes both or reverts both. The Atom execution is the atomic boundary. The bank journals are written afterwards by the control plane. See [SETTLEMENT_FINALITY.md](SETTLEMENT_FINALITY.md) for the finality layers and failure semantics.

### Pricing

Reference rates are signed synthetic Ed25519 observations and are clearly labelled as reference rates, not executable prices. An executable quote is created with an explicit spread and is expiring:

```text
executable_rate = quantize8(reference_rate × (1 − fee_bps / 10000))
delivery_minor  = quantize_minor(source_minor / 100 × executable_rate, quote_currency)
                   − fixed_fee_minor
```

The recorded EUR→USD example in [evidence/real-chain-verification.json](../evidence/real-chain-verification.json):

- source: EUR 10,000.00 (1,000,000 minor units);
- reference: 1.0815;
- fee: 5 bps (0.0005);
- executable rate: 1.08095925;
- delivery: USD 10,809.59 (1,080,959 minor);
- implicit fee versus reference conversion: USD 5.41.

The USD→CHF example delivered CHF 8,603.70 (860,370 minor) from USD 10,000.00 at the synthetic reference 0.8608 less 5 bps.

Quotes expire after the configured TTL (30 seconds in local config). Acceptance is idempotence-guarded by the payment saga and is recorded as EAS evidence when the real evidence backend is used. An expired quote cannot be accepted.

### Liquidity provider

The `FX-LP` participant is synthetic and is the counterparty for both PvP legs. It is not a market maker, bank or regulated liquidity provider. The quote includes a synthetic source tag, and the evidence records the reference observation timestamp and fee basis.

## Bank liability and token supply

For each legal issuer:

```text
bank deposit liability = Σ credits to DEPOSIT:* accounts − Σ debits to DEPOSIT:* accounts
Noto supply            = confirmed mints − confirmed burns (locked PvP positions are tracked separately)
```

The bank ledger in the control plane covers only journals recorded there. Noto supply in real mode is derived from confirmed mint/burn receipts (the upstream Noto contract does not expose a reliable totalSupply RPC). The real-chain bridge tracks the operations it has confirmed and can be queried for supply. Reconciliation compares these two independent records and raises findings when they differ. A positive finding is not automatically "fixed"; it is evidence that an operator must investigate.

The funding contra-account, central-bank money, interbank settlement and legal obligations are **not** part of this PoC.

## Fund units

The fund service models a synthetic MMF/ETF-style fund with:

- an `FUND-AGORA-MMF-001` identifier;
- an internal unit position per participant;
- a net asset value (`NAV`) derived from synthetic signed observations;
- subscription and redemption events;
- an internal unit ledger and unit reconciliation.

Cash subscription and redemption use the corporate's deposit accounts and transfer tokens in tests. **Fund units are not Noto tokens in this PoC.** A future design could tokenise units with Noto or another permitted token standard, but that is not implemented. Fund units do not create a deposit liability of a booking centre; the fund is a separate legal relationship.

## Treasury

The treasury service consumes synthetic forecasts and policies and reports projected cash, required reserve, surplus and investment capacity. It is a decision-support calculation, not an investment engine and not an accounting consolidation of all booking centres. Forecast, funding and asset selection services could be built on top later.

## Reconciliation logic

A reconciliation run examines:

- bank deposit balances versus token balances per account;
- total bank deposit liability versus Noto supply per issuer;
- booking confirmations and journal consistency;
- missing or duplicate journals;
- EAS evidence references;
- ISO 20022 lifecycle records.

The real-chain run ended with status `MATCHED` and zero findings after all transactions. Tests deliberately remove or duplicate records to prove that findings are produced. See [agora/reconciliation.py](../agora/reconciliation.py) and the reconciliation tests.

## What would be needed for a real financial model

A production bank would additionally need regulated entity permissions, customer money safeguarding, liquidity and capital treatment, reserves, nostro/correspondent accounts, central-bank settlement, collateral and margin, credit risk, accounting standards, tax, sanctions and AML controls, independent audit, legal documentation and resolution arrangements. None of these are simulated as if they were real.
