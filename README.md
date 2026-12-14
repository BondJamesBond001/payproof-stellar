# PayProof

Verify a Stellar bounty payout against an invoice, without wallet access.

An explorer link shows a transaction. PayProof checks whether a particular
payment operation actually matches the expected payer, recipient, amount,
asset issuer, memo and time window. It returns explicit rejection reasons and
a JSON report suitable for a payout review or CI job.

This is an early prototype for Stellar Hacks: Full Orbit. No submission or
award is claimed. Development used AI assistance, with executable tests and
a real testnet demonstration. It is not a custodial service.

## Run the working demo

Python 3.11 or newer. The checker has **no third-party dependencies**.
Open a terminal in this repository and run:

```console
python -m payproof check examples/testnet-run-2/manifest.json --offline examples/testnet-run-2/evidence.json
```

This is fully offline and produces **2/2 matched**. It checks consistency of
the included snapshot, which is not independently authenticated.

For a fresh read of the official Stellar testnet API, omit `--offline`:

```console
python -m payproof check examples/testnet-run-2/manifest.json --json
```

The live command was independently run successfully on December 14, 2026.
Testnet history can reset or be pruned; a later 404 is `unavailable`, not proof
that the payment never happened. No API key, account or wallet is needed.

Show the rejection demo:

```console
python -m payproof check examples/testnet-run-2/rejections.json --offline examples/testnet-run-2/evidence.json
```

Expected results: five mismatches (wrong issuer, amount, memo, payer and time),
one ambiguous payment, and two invoices rejected for reusing one operation.
**Exit code 1 is expected for this rejection demo.**

Exit codes: `0` all invoices matched; `1` at least one invoice not matched,
including unavailable evidence; `2` invalid input or a file error; `130`
interrupted. These codes describe reconciliation, not balances or prize income.

## Verifiable on-chain demonstration

The demo tool created disposable testnet accounts and sent an original testnet
transaction containing three payments: 25 TESTUSD and two identical payments
of 3.125 XLM. TESTUSD is a custom demonstration asset, **not USDC**. The second
native payment intentionally tests ambiguity. The transaction source is a
channel account; payment operations use a different source account.

- [Payout transaction](https://horizon-testnet.stellar.org/transactions/6c3ad5c34e8d19fcb7727930a4e0f0414a8514d1a527a2292f0601b7a35ec3e9)
- [All three operations](https://horizon-testnet.stellar.org/transactions/6c3ad5c34e8d19fcb7727930a4e0f0414a8514d1a527a2292f0601b7a35ec3e9/operations?limit=200&order=asc)
- `examples/testnet-run-2/provenance.json`: public account references and SDK version.
- `examples/testnet-run-2/live-report.json`: independent live CLI result.
- `examples/testnet-run-2/evidence.json`: reproducible offline snapshot.

All tokens in this demonstration have **zero monetary value**. No real money
was earned, spent or requested. Ephemeral testnet private keys were not saved.

## Write a payout manifest

Start with `examples/testnet-run-2/manifest.json`. Version 1 accepts only these
top-level keys: `version`, `network` (`testnet` or `public`), and `invoices`.
Each invoice requires:

- Unique `id`, valid unmuxed `payer` and `recipient` G-addresses.
- `transaction_hash`, a 64-character lowercase hex string.
- Positive `amount` as a decimal **string**, with at most seven fractional digits.
- `asset`: `{"type":"native"}` or
  `{"type":"credit","code":"USDC","issuer":"G..."}`. Supply the actual
  issuer's complete valid address; the code alone never identifies an asset.
- `memo`: `{"type":"none"}`, `{"type":"text","value":"reference"}`
  or `{"type":"id","value":"42"}`. Text is nonempty and at most 28 UTF-8 bytes.

Optional fields: `operation_id` (a decimal string), `not_before` and `not_after`
(ISO timestamps with timezones, inclusive). Set a time window and a distinct
memo reference when reviewing a new invoice. Omitting a time bound allows
historic payments outside that bound. The tool cannot infer invoice ownership
from a transaction hash alone.

If two operations match one invoice, specify `operation_id`. One operation may
not satisfy two invoices in the same manifest, even when claimed under different
transaction hashes. Duplicate prevention is **limited to the current batch**;
there is no persistent claims database across separate runs.

Save report and fetched evidence without overwriting existing files:

```console
python -m payproof check examples/testnet-run-2/manifest.json --output my-report.json --save-evidence my-evidence.json
```

Both output paths must be new. JSON reports include input digests for comparison;
digests identify content and do not authenticate a snapshot or a report's author.

## Trust and current limits

- Live checks trust the official Horizon HTTPS service for the selected network.
  PayProof checks its network passphrase, uses fixed endpoints, does not follow
  redirects or response-provided links, and requires complete operation data.
  It does not independently verify ledger consensus or transaction signatures.
- Offline mode always identifies the evidence as an untrusted snapshot, even
  if a supplied JSON file claims to be live or trusted.
- Supported transfers: classic direct `payment`, unmuxed G-addresses, native XLM
  and issued credit assets; memo types none, text and id. Amount matching is exact.
- Fee bumps, muxed subaccounts, path payments, Soroban transfers, claimable
  balances, hash/return memos and partial/aggregated payments are unsupported.
  Unsupported evidence is not credited as a matching payment.
- Text memos require Horizon's raw `memo_bytes`, avoiding sanitized display text.
- A historic payment is not proof of current wallet balance, asset value,
  issuer solvency, irreversibility of clawback-enabled assets, identity, KYC
  eligibility, tax treatment or a contest win. Self-payments are rejected.
- Do not put secret keys, seed phrases or sensitive personal data in manifests.
  The checker only needs public payment expectations.

## Validate and reproduce

```console
python -m unittest discover -s tests -v
```

Tests cover false matches, wrong issuer and payer, one-stroop discrepancies,
misleading memo text, incomplete data, wrong networks, duplicate claims,
unsupported transfers, output protection and CLI behavior. The offline suite
uses only the standard library and does not send network requests.

To create a **new disposable testnet** demonstration, optionally install
`requirements-demo.txt` in an isolated environment, then run:

```console
python tools/testnet_demo.py examples/my-new-testnet-run
```

The output directory must not exist. This separate developer tool uses
Friendbot and Stellar Python SDK 16.1.1; it has no mainnet option and does not
load existing keys. The runtime checker never signs or submits transactions.

## Implementation and sources

`core.py` contains pure schema validation and reconciliation. `client.py` reads
Horizon. `__main__.py` provides human-readable output and JSON reports. Tests
and the original testnet evidence are included so judges can reproduce results.

- [Horizon payment object](https://developers.stellar.org/docs/data/apis/horizon/api-reference/resources/payments/object)
- [Transaction operations endpoint](https://developers.stellar.org/docs/data/apis/horizon/api-reference/retrieve-a-transactions-operations)
- [Operation and transaction semantics](https://developers.stellar.org/docs/learn/fundamentals/transactions/operations-and-transactions)
- [Stellar Python SDK payment example](https://stellar-sdk.readthedocs.io/en/latest/payment.html)

License: MIT. See `LICENSE`.
