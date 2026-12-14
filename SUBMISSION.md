# Draft submission: PayProof

Status: local draft, not registered, published or submitted. Human entrant's
DoraHacks profile and public source repository are still required. Russia-based
payee eligibility and AI-assisted development acceptance remain unconfirmed.

## Short description

PayProof checks whether a Stellar bounty payment actually matches its invoice,
without wallet access. It compares exact amount, payer, recipient, asset issuer,
memo and time, and rejects ambiguous or reused operations within a payout batch.

## The problem and intended user

A bounty organizer or freelancer can receive an explorer link that points to
the wrong payment, a same-code token with another issuer, an old transfer or an
operation already claimed for a different invoice. Reviewing these fields by
hand becomes repetitive across a batch. This is a product hypothesis; no user
interviews, customers, revenue or adoption are claimed.

## What works

The Python CLI checks public Stellar Horizon records or an explicitly untrusted
offline snapshot, with no wallet secrets or API keys. It emits readable rejection
reasons, machine-readable reports and deterministic input digests. The runtime
uses only the Python standard library. See README for the full supported scope.

An original testnet demonstration issued 25 TESTUSD and made two 3.125 XLM
payments in one channel-source transaction. The tool matched two selected
invoices and correctly rejected eight adversarial claims. A separate live CLI
run re-fetched the records successfully. Demo tokens have no monetary value.

Transaction:
https://horizon-testnet.stellar.org/transactions/6c3ad5c34e8d19fcb7727930a4e0f0414a8514d1a527a2292f0601b7a35ec3e9

## Run

From the public repository root, with Python 3.11+:

```console
python -m payproof check examples/testnet-run-2/manifest.json --offline examples/testnet-run-2/evidence.json
python -m unittest discover -s tests -v
```

For a fresh on-chain observation, remove the `--offline` option and its path.
Testnet history may reset or expire; a saved snapshot remains replayable but
cannot independently prove settlement.

## What is unfinished

No persistent cross-run claims database, fee-bump support, muxed account support,
path payments or Soroban support. No independent consensus verification, live
hosted UI, current-balance calculation, fiat valuation or automatic payouts.
There is no production deployment or external security audit.

## Development and disclosure

Implemented on December 14, 2026, after Full Orbit's submission window opened.
AI-assisted design, implementation and review; no claim that a human wrote every
line unaided. Uses official Stellar public APIs; the optional testnet generator
uses Stellar Python SDK 16.1.1. Dependencies and their licenses must be preserved.
The submitter must review and understand the project and confirm eligibility.

Before submission: publish the source under the included license, link the real
repository and participant profile, resolve eligibility/AI-policy questions, and
review all claims against the actual artifacts. No external messages were sent.
