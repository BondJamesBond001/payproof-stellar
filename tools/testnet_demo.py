"""Create public TESTNET evidence; never reads a user's wallet or mainnet keys.

Optional development tool. Requires stellar-sdk==16.1.1. Runtime CLI does not.
Ephemeral testnet private keys exist only in memory and are never saved/printed.
Run once per output directory: python tools/testnet_demo.py NEW_DIRECTORY
"""

from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from stellar_sdk import Asset, Keypair, Network, Server, TransactionBuilder

# Allow launching this developer tool directly from a source checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from payproof.client import ENDPOINTS, PASSPHRASES, collect_evidence
from payproof.core import reconcile

HORIZON = ENDPOINTS["testnet"]
FRIENDBOT = "https://friendbot.stellar.org"


def write(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=True) + "\n")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tools/testnet_demo.py NEW_DIRECTORY")
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=False)
    server = Server(HORIZON)
    if server.root().call()["network_passphrase"] != PASSPHRASES["testnet"]:
        raise SystemExit("Refusing: endpoint is not Stellar testnet")
    payer, recipient, channel, other_issuer = (Keypair.random() for _ in range(4))
    print("Creating three disposable testnet accounts with Friendbot (no real funds).", flush=True)
    for key in (payer, recipient, channel):
        response = requests.get(FRIENDBOT, params={"addr": key.public_key}, timeout=45)
        if response.status_code != 200:
            raise RuntimeError(
                f"Friendbot HTTP {response.status_code}: {response.text[:600]}"
            )

    asset = Asset("TESTUSD", payer.public_key)
    trust = (
        TransactionBuilder(
            server.load_account(recipient.public_key),
            Network.TESTNET_NETWORK_PASSPHRASE,
            base_fee=100,
        )
        .append_change_trust_op(asset)
        .set_timeout(120)
        .build()
    )
    trust.sign(recipient)
    trust_response = server.submit_transaction(trust)
    memo = "payproof-demo"
    # Channel pays the fee; payment source is the payer, not transaction source.
    payout = (
        TransactionBuilder(
            server.load_account(channel.public_key),
            Network.TESTNET_NETWORK_PASSPHRASE,
            base_fee=100,
        )
        .add_text_memo(memo)
        .append_payment_op(recipient.public_key, asset, "25.0000000", source=payer.public_key)
        .append_payment_op(recipient.public_key, Asset.native(), "3.1250000", source=payer.public_key)
        .append_payment_op(recipient.public_key, Asset.native(), "3.1250000", source=payer.public_key)
        .set_timeout(120)
        .build()
    )
    payout.sign(channel)
    payout.sign(payer)
    payout_response = server.submit_transaction(payout)
    tx_hash = payout_response["hash"]
    operations = server.operations().for_transaction(tx_hash).limit(200).call()["_embedded"]["records"]
    if len(operations) != 3:
        raise RuntimeError("Expected three testnet payment operations")
    now = datetime.now(timezone.utc)
    common = {
        "payer": payer.public_key,
        "recipient": recipient.public_key,
        "memo": {"type": "text", "value": memo},
        "transaction_hash": tx_hash,
        "not_before": (now - timedelta(minutes=10)).isoformat(),
        "not_after": (now + timedelta(minutes=10)).isoformat(),
    }
    credit = {
        **common,
        "id": "bounty-testusd",
        "amount": "25.0000000",
        "asset": {"type": "credit", "code": "TESTUSD", "issuer": payer.public_key},
        "operation_id": operations[0]["id"],
    }
    native = {
        **common,
        "id": "bounty-xlm",
        "amount": "3.1250000",
        "asset": {"type": "native"},
        "operation_id": operations[1]["id"],
    }
    manifest = {"version": 1, "network": "testnet", "invoices": [credit, native]}
    evidence = collect_evidence(manifest)
    report = reconcile(manifest, evidence, mode="live")
    if report["summary"]["matched"] != 2:
        write(output / "unexpected-report.json", report)
        raise RuntimeError("Live payments did not match; inspect unexpected-report.json")

    negatives = []
    for invoice_id, field, value in (
        ("wrong-issuer", "asset", {"type": "credit", "code": "TESTUSD", "issuer": other_issuer.public_key}),
        ("wrong-amount", "amount", "24.9999999"),
        ("wrong-memo", "memo", {"type": "text", "value": "someone-elses-bounty"}),
        ("wrong-payer", "payer", channel.public_key),
        ("old-payment", "not_before", (now + timedelta(minutes=1)).isoformat()),
    ):
        invoice = copy.deepcopy(credit)
        invoice.update({"id": invoice_id, field: value})
        negatives.append(invoice)
    ambiguous = copy.deepcopy(native)
    ambiguous["id"] = "ambiguous-native"
    del ambiguous["operation_id"]
    negatives.append(ambiguous)
    for invoice_id in ("reused-credit-a", "reused-credit-b"):
        invoice = copy.deepcopy(credit)
        invoice["id"] = invoice_id
        negatives.append(invoice)
    rejection_manifest = {"version": 1, "network": "testnet", "invoices": negatives}
    rejection_report = reconcile(rejection_manifest, evidence, mode="live")
    expected = ["mismatch"] * 5 + ["ambiguous", "reused_operation", "reused_operation"]
    if [row["status"] for row in rejection_report["results"]] != expected:
        write(output / "unexpected-rejections.json", rejection_report)
        raise RuntimeError("Rejection scenarios did not behave as expected")

    write(output / "manifest.json", manifest)
    write(output / "evidence.json", evidence)
    write(output / "initial-live-report.json", report)
    write(output / "rejections.json", rejection_manifest)
    write(output / "initial-live-rejections.json", rejection_report)
    write(output / "provenance.json", {
        "network": "testnet",
        "monetary_value": 0,
        "created_at": now.isoformat(),
        "tool": "tools/testnet_demo.py",
        "sdk_version": "16.1.1",
        "payout_transaction": tx_hash,
        "trustline_transaction": trust_response["hash"],
        "horizon_transaction_url": f"{HORIZON}/transactions/{tx_hash}",
        "horizon_operations_url": f"{HORIZON}/transactions/{tx_hash}/operations?limit=200&order=asc",
        "payer": payer.public_key,
        "recipient": recipient.public_key,
        "channel": channel.public_key,
        "note": "Disposable testnet demonstration, not income. No private keys were stored. Testnet history can reset or be pruned. Saved evidence is a snapshot, not independent proof.",
    })
    print(json.dumps({
        "testnet_transaction_hash": tx_hash,
        "matched_invoices": report["summary"]["matched"],
        "rejection_scenarios": len(negatives),
        "real_money_earned": 0,
        "output": str(output),
    }, indent=2))


if __name__ == "__main__":
    main()
