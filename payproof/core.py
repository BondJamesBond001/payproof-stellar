"""Fail-closed reconciliation of classic Stellar payment evidence.

This module verifies the consistency of supplied Horizon data. It does not
authenticate offline snapshots, validate ledger consensus, or send transactions.
Only unmuxed G-addresses and classic ``payment`` operations are supported.
"""

from __future__ import annotations

import base64
import binascii
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re


_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_DIGITS = re.compile(r"[0-9]+\Z", re.ASCII)
_AMOUNT = re.compile(r"[0-9]+(?:\.[0-9]{1,7})?\Z", re.ASCII)
_CODE = re.compile(r"[A-Za-z0-9]{1,12}\Z", re.ASCII)
_ADDRESS = re.compile(r"G[A-Z2-7]{55}\Z", re.ASCII)
_MAX_AMOUNT = Decimal("922337203685.4775807")
_MAX_UINT64 = 18446744073709551615
_INVOICE_REQUIRED = {
    "id", "payer", "recipient", "amount", "asset", "memo", "transaction_hash"
}
_INVOICE_OPTIONAL = {"operation_id", "not_before", "not_after"}
_MUXED_FIELDS = {
    "from_muxed", "from_muxed_id", "to_muxed", "to_muxed_id",
    "source_account_muxed", "source_account_muxed_id",
}
_STATUSES = ("matched", "mismatch", "unavailable", "ambiguous", "reused_operation")


def _object(value, path, required, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    missing = set(required) - value.keys()
    unknown = value.keys() - set(required) - set(optional)
    if missing:
        raise ValueError(f"{path} missing fields: {', '.join(sorted(missing))}")
    if unknown:
        raise ValueError(f"{path} has unknown fields: {', '.join(sorted(map(str, unknown)))}")


def _g_address(value):
    if not isinstance(value, str) or not _ADDRESS.fullmatch(value):
        return False
    try:
        raw = base64.b32decode(value)
    except (ValueError, binascii.Error):
        return False
    return (
        len(raw) == 35
        and raw[0] == 48
        and binascii.crc_hqx(raw[:-2], 0).to_bytes(2, "little") == raw[-2:]
        and base64.b32encode(raw).decode("ascii") == value
    )


def _amount(value):
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise ValueError("amount must be a plain positive decimal string with at most 7 fractional digits")
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid amount") from exc
    if parsed <= 0 or parsed > _MAX_AMOUNT:
        raise ValueError("amount is outside the positive Stellar int64 stroop range")
    return parsed


def _decimal_id(value, *, uint64=False):
    if not isinstance(value, str) or not _DIGITS.fullmatch(value):
        raise ValueError("identifier must be an unsigned decimal string")
    # Do not convert unbounded input to int (Python also limits such conversions).
    normalized = value.lstrip("0") or "0"
    if uint64 and (len(normalized) > 20 or (len(normalized) == 20 and normalized > str(_MAX_UINT64))):
        raise ValueError("memo id is outside uint64 range")
    return normalized


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be an aware ISO datetime string")
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("timestamp must have a timezone")
        return parsed
    except (ValueError, OverflowError) as exc:
        raise ValueError("timestamp must be an aware ISO datetime string") from exc


def validate_manifest(manifest: dict) -> None:
    """Validate the complete strict invoice schema; raise ValueError on failure."""
    _object(manifest, "manifest", {"version", "network", "invoices"})
    if type(manifest["version"]) is not int or manifest["version"] != 1:
        raise ValueError("manifest.version must be integer 1")
    if manifest["network"] not in ("testnet", "public"):
        raise ValueError("manifest.network must be testnet or public")
    if not isinstance(manifest["invoices"], list) or not 1 <= len(manifest["invoices"]) <= 200:
        raise ValueError("manifest.invoices must be a nonempty list of at most 200 invoices")
    seen = set()
    for index, invoice in enumerate(manifest["invoices"]):
        path = f"invoices[{index}]"
        _object(invoice, path, _INVOICE_REQUIRED, _INVOICE_OPTIONAL)
        invoice_id = invoice["id"]
        if not isinstance(invoice_id, str) or not invoice_id:
            raise ValueError(f"{path}.id must be a nonempty string")
        if invoice_id in seen:
            raise ValueError(f"duplicate invoice id: {invoice_id}")
        seen.add(invoice_id)
        for field in ("payer", "recipient"):
            if not _g_address(invoice[field]):
                raise ValueError(f"{path}.{field} must be a valid unmuxed Stellar G-address")
        if invoice["payer"] == invoice["recipient"]:
            raise ValueError(f"{path}: payer and recipient must differ; self-payment is not a payout")
        try:
            _amount(invoice["amount"])
        except ValueError as exc:
            raise ValueError(f"{path}.amount: {exc}") from exc
        asset = invoice["asset"]
        if not isinstance(asset, dict):
            raise ValueError(f"{path}.asset must be an object")
        if asset.get("type") == "native":
            _object(asset, f"{path}.asset", {"type"})
        elif asset.get("type") == "credit":
            _object(asset, f"{path}.asset", {"type", "code", "issuer"})
            if not isinstance(asset["code"], str) or not _CODE.fullmatch(asset["code"]):
                raise ValueError(f"{path}.asset.code must have 1–12 ASCII alphanumeric characters")
            if not _g_address(asset["issuer"]):
                raise ValueError(f"{path}.asset.issuer must be a valid Stellar G-address")
        else:
            raise ValueError(f"{path}.asset.type must be native or credit")
        memo = invoice["memo"]
        if not isinstance(memo, dict):
            raise ValueError(f"{path}.memo must be an object")
        if memo.get("type") == "none":
            _object(memo, f"{path}.memo", {"type"})
        elif memo.get("type") == "text":
            _object(memo, f"{path}.memo", {"type", "value"})
            try:
                valid_text = isinstance(memo["value"], str) and 1 <= len(memo["value"].encode("utf-8")) <= 28
            except UnicodeEncodeError:
                valid_text = False
            if not valid_text:
                raise ValueError(f"{path}.memo.value must be nonempty UTF-8 text of at most 28 bytes")
        elif memo.get("type") == "id":
            _object(memo, f"{path}.memo", {"type", "value"})
            _decimal_id(memo["value"], uint64=True)
        else:
            raise ValueError(f"{path}.memo.type must be none, text or id")
        if not isinstance(invoice["transaction_hash"], str) or not _HASH.fullmatch(invoice["transaction_hash"]):
            raise ValueError(f"{path}.transaction_hash must be 64 lowercase hexadecimal characters")
        if "operation_id" in invoice:
            _decimal_id(invoice["operation_id"])
        before = _timestamp(invoice["not_before"]) if "not_before" in invoice else None
        after = _timestamp(invoice["not_after"]) if "not_after" in invoice else None
        if before is not None and after is not None and before > after:
            raise ValueError(f"{path}.not_before must not exceed not_after")


def _row(invoice, status, reasons, operation_id=None):
    return {
        "invoice_id": invoice["id"], "status": status,
        "reasons": list(dict.fromkeys(reasons)),
        "transaction_hash": invoice["transaction_hash"], "operation_id": operation_id,
    }


def _payment_differences(invoice, operation):
    reasons = []
    if operation["type"] != "payment":
        return ["unsupported_operation_type: only classic payment is supported"]
    if any(operation.get(field) is not None for field in _MUXED_FIELDS):
        reasons.append("unsupported_muxed_address: only unmuxed G-address payments are supported")
    if operation.get("transaction_successful") is not True:
        reasons.append("operation_transaction_not_successful")
    if operation.get("from") != invoice["payer"]:
        reasons.append("payer_mismatch")
    if operation.get("to") != invoice["recipient"]:
        reasons.append("recipient_mismatch")
    try:
        if _amount(operation.get("amount")) != _amount(invoice["amount"]):
            reasons.append("amount_mismatch")
    except ValueError:
        reasons.append("invalid_payment_amount")
    asset = invoice["asset"]
    if asset["type"] == "native":
        if operation.get("asset_type") != "native":
            reasons.append("asset_type_mismatch")
    else:
        expected_type = "credit_alphanum4" if len(asset["code"]) <= 4 else "credit_alphanum12"
        if operation.get("asset_type") != expected_type:
            reasons.append("asset_type_mismatch")
        if operation.get("asset_code") != asset["code"]:
            reasons.append("asset_code_mismatch")
        if operation.get("asset_issuer") != asset["issuer"]:
            reasons.append("asset_issuer_mismatch")
    return reasons


def _reconcile_one(invoice, entry):
    if not isinstance(entry, dict):
        return _row(invoice, "unavailable", ["missing_transaction_evidence"])
    if "error" in entry:
        error = entry["error"]
        kind = error.get("kind", "unknown") if isinstance(error, dict) else "invalid_error"
        return _row(invoice, "unavailable", [f"evidence_fetch_error: {kind}"])
    tx = entry.get("transaction")
    operations = entry.get("operations")
    if not isinstance(tx, dict) or not isinstance(operations, list):
        return _row(invoice, "unavailable", ["transaction_object_and_complete_operations_list_required"])
    if tx.get("fee_bump_transaction") or tx.get("inner_transaction"):
        return _row(invoice, "unavailable", ["unsupported_fee_bump: fee-bump and inner-transaction aliases are outside this MVP"])
    required_tx = {"hash", "successful", "created_at", "operation_count", "memo_type"}
    if required_tx - tx.keys():
        return _row(invoice, "unavailable", ["missing_transaction_fields: " + ", ".join(sorted(required_tx - tx.keys()))])
    if tx["hash"] != invoice["transaction_hash"]:
        return _row(invoice, "mismatch", ["transaction_hash_mismatch"])
    if tx["successful"] is not True:
        return _row(invoice, "mismatch", ["transaction_not_successful"])
    try:
        created_at = _timestamp(tx["created_at"])
    except ValueError:
        return _row(invoice, "unavailable", ["invalid_transaction_created_at"])
    if type(tx["operation_count"]) is not int or not 1 <= tx["operation_count"] <= 100:
        return _row(invoice, "unavailable", ["invalid_operation_count: classic transactions require an integer from 1 to 100"])
    if tx["operation_count"] != len(operations):
        return _row(invoice, "unavailable", ["incomplete_operations: operation_count_does_not_match_list"])
    seen_ids = set()
    for operation in operations:
        if not isinstance(operation, dict):
            return _row(invoice, "unavailable", ["invalid_operation_object"])
        missing = {"id", "type", "transaction_hash", "transaction_successful", "created_at"} - operation.keys()
        if missing:
            return _row(invoice, "unavailable", ["missing_operation_fields: " + ", ".join(sorted(missing))])
        try:
            normalized_id = _decimal_id(operation["id"])
        except ValueError:
            return _row(invoice, "unavailable", ["invalid_operation_id"])
        if normalized_id in seen_ids:
            return _row(invoice, "unavailable", ["duplicate_operation_ids"])
        seen_ids.add(normalized_id)
        if operation["transaction_hash"] != invoice["transaction_hash"]:
            return _row(invoice, "mismatch", ["operation_transaction_hash_mismatch"])
        try:
            operation_created_at = _timestamp(operation["created_at"])
        except ValueError:
            return _row(invoice, "unavailable", ["invalid_operation_created_at: an aware ISO datetime is required"])
        if operation_created_at != created_at:
            return _row(invoice, "unavailable", ["operation_created_at_mismatch: operation and transaction timestamps must agree"])
        if not isinstance(operation["type"], str):
            return _row(invoice, "unavailable", ["invalid_operation_type"])
        if operation["transaction_successful"] is not True:
            return _row(invoice, "mismatch", ["operation_transaction_not_successful"])
        if operation["type"] == "payment":
            if "type_i" not in operation:
                return _row(invoice, "unavailable", ["missing_payment_type_i: Horizon payment type_i must be 1"])
            if type(operation["type_i"]) is not int or operation["type_i"] != 1:
                return _row(invoice, "unavailable", ["inconsistent_payment_type: payment requires integer type_i 1"])
            fields = {"from", "to", "amount", "asset_type"}
            if operation.get("asset_type") in ("credit_alphanum4", "credit_alphanum12"):
                fields |= {"asset_code", "asset_issuer"}
            if fields - operation.keys():
                return _row(invoice, "unavailable", ["incomplete_payment_fields"])
            try:
                _amount(operation["amount"])
            except ValueError:
                return _row(invoice, "unavailable", ["invalid_payment_amount"])
    reasons = []
    if "not_before" in invoice and created_at < _timestamp(invoice["not_before"]):
        reasons.append("transaction_before_not_before")
    if "not_after" in invoice and created_at > _timestamp(invoice["not_after"]):
        reasons.append("transaction_after_not_after")
    memo = invoice["memo"]
    if tx["memo_type"] != memo["type"]:
        reasons.append("memo_type_mismatch")
    elif memo["type"] == "none":
        if tx.get("memo") is not None:
            reasons.append("unexpected_memo_value")
        if tx.get("memo_bytes") not in (None, ""):
            reasons.append("unexpected_memo_bytes: memo type none must not carry raw memo bytes")
    elif memo["type"] == "text":
        # Horizon's display string may sanitize arbitrary memo bytes. The raw
        # bytes, when supplied, take precedence and must be strict base64.
        try:
            if "memo_bytes" not in tx:
                return _row(invoice, "unavailable", ["missing_transaction_memo_bytes: sanitized display text cannot establish exact memo bytes"])
            if not isinstance(tx["memo_bytes"], str):
                raise ValueError("memo_bytes is not a string")
            raw_memo = base64.b64decode(tx["memo_bytes"], validate=True)
        except (ValueError, binascii.Error):
            return _row(invoice, "unavailable", ["invalid_transaction_memo_bytes"])
        if raw_memo != memo["value"].encode("utf-8"):
            reasons.append("memo_bytes_mismatch")
    elif "memo" not in tx:
        return _row(invoice, "unavailable", ["missing_transaction_memo"])
    elif memo["type"] == "id":
        try:
            observed_id = _decimal_id(tx["memo"], uint64=True)
        except ValueError:
            return _row(invoice, "unavailable", ["invalid_transaction_memo_id: an unsigned uint64 decimal string is required"])
        if observed_id != _decimal_id(memo["value"], uint64=True):
            reasons.append("memo_value_mismatch")
    if reasons:
        return _row(invoice, "mismatch", reasons)
    if "operation_id" in invoice:
        requested = _decimal_id(invoice["operation_id"])
        selected = [op for op in operations if _decimal_id(op["id"]) == requested]
        if not selected:
            return _row(invoice, "mismatch", ["requested_operation_not_found"])
        differences = _payment_differences(invoice, selected[0])
        if differences:
            return _row(invoice, "mismatch", differences)
        return _row(invoice, "matched", ["classic_payment_matches_invoice"], selected[0]["id"])
    candidates = [op for op in operations if not _payment_differences(invoice, op)]
    if not candidates:
        no_match_reasons = ["no_matching_classic_payment"]
        if operations and not any(op["type"] == "payment" for op in operations):
            no_match_reasons.append("unsupported_operation_type: only classic payment is supported")
        if any(any(op.get(field) is not None for field in _MUXED_FIELDS) for op in operations):
            no_match_reasons.append("unsupported_muxed_address: only unmuxed G-address payments are supported")
        return _row(invoice, "mismatch", no_match_reasons)
    if len(candidates) != 1:
        return _row(invoice, "ambiguous", ["multiple_matching_payments: specify operation_id"])
    return _row(invoice, "matched", ["classic_payment_matches_invoice"], candidates[0]["id"])


def reconcile(manifest: dict, evidence: dict, *, mode="offline") -> dict:
    """Reconcile complete Horizon records, without network access or side effects.

    ``mode`` describes how the caller obtained evidence. It does not authenticate
    that evidence; the CLI must reserve ``live`` for its own official HTTPS fetch.
    A matched operation ID cannot satisfy multiple invoices in the same network,
    even when supplied under different transaction hashes.
    """
    validate_manifest(manifest)
    if mode not in ("offline", "live"):
        raise ValueError("mode must be offline or live")
    global_error = None
    if not isinstance(evidence, dict):
        global_error = "evidence_must_be_an_object"
    elif type(evidence.get("version")) is not int or evidence.get("version") != 1:
        global_error = "unsupported_evidence_version"
    elif evidence.get("network") != manifest["network"]:
        global_error = "evidence_network_mismatch"
    elif not isinstance(evidence.get("transactions"), dict):
        global_error = "missing_transactions_object"
    results = []
    for invoice in manifest["invoices"]:
        if global_error:
            results.append(_row(invoice, "unavailable", [global_error]))
        else:
            results.append(_reconcile_one(invoice, evidence["transactions"].get(invoice["transaction_hash"])))
    claims = defaultdict(list)
    for row in results:
        if row["status"] == "matched":
            claims[_decimal_id(row["operation_id"])].append(row)
    for rows in claims.values():
        if len(rows) > 1:
            for row in rows:
                row["status"] = "reused_operation"
                row["reasons"] = ["reused_operation: the same network operation ID is claimed by multiple invoices"]
    counts = Counter(row["status"] for row in results)
    warning = (
        "Offline evidence is an untrusted snapshot; consistency checks do not prove settlement."
        if mode == "offline" else
        "Live results describe an official Horizon HTTPS observation supplied by the caller; "
        "they are not independent ledger consensus verification."
    )
    return {
        "version": 1, "network": manifest["network"], "mode": mode,
        "warning": warning, "results": results,
        "summary": {"total": len(results), **{status: counts[status] for status in _STATUSES}},
    }
