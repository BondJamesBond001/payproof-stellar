"""Adversarial payout checks: a false match could credit the wrong invoice."""

import base64
import copy
import unittest

from payproof.core import reconcile, validate_manifest

# Independent golden StrKeys generated with Stellar Python SDK 16.1.1 from
# raw public-key bytes 0x01, 0x02 and 0x03. These are fixture public keys only.
PAYER = "GAAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQDZ7H"
RECIPIENT = "GABAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEAQCAIBAEJXA"
OTHER = "GABQGAYDAMBQGAYDAMBQGAYDAMBQGAYDAMBQGAYDAMBQGAYDAMBQHGPC"
TX = "a" * 64
DATE = "2026-12-14T20:00:00Z"


def fixtures():
    invoice = {
        "id": "bounty-42", "payer": PAYER, "recipient": RECIPIENT,
        "amount": "25.0000000",
        "asset": {"type": "credit", "code": "TESTUSD", "issuer": PAYER},
        "memo": {"type": "text", "value": "bounty-42"},
        "transaction_hash": TX,
        "not_before": DATE, "not_after": DATE,
    }
    tx = {
        "hash": TX, "successful": True, "created_at": DATE,
        "operation_count": 1, "source_account": OTHER,
        "memo_type": "text", "memo": "bounty-42",
        "memo_bytes": base64.b64encode(b"bounty-42").decode("ascii"),
    }
    operation = {
        "id": "26843277638397953", "type": "payment", "type_i": 1,
        "transaction_hash": TX, "transaction_successful": True,
        "created_at": DATE, "source_account": PAYER,
        "from": PAYER, "to": RECIPIENT, "amount": "25.0000000",
        "asset_type": "credit_alphanum12", "asset_code": "TESTUSD", "asset_issuer": PAYER,
    }
    manifest = {"version": 1, "network": "testnet", "invoices": [invoice]}
    evidence = {"version": 1, "network": "testnet", "transactions": {
        TX: {"transaction": tx, "operations": [operation]}
    }}
    return manifest, evidence


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.evidence = fixtures()
        self.invoice = self.manifest["invoices"][0]
        self.entry = self.evidence["transactions"][TX]
        self.tx = self.entry["transaction"]
        self.op = self.entry["operations"][0]

    def status(self):
        return reconcile(self.manifest, self.evidence)["results"][0]["status"]

    def test_exact_credit_payment_matches_operation_source_not_fee_source(self):
        self.assertNotEqual(self.tx["source_account"], self.invoice["payer"])
        self.assertEqual(self.status(), "matched")

    def test_wrong_issuer_same_token_code_is_rejected(self):
        self.invoice["asset"]["issuer"] = OTHER
        self.assertEqual(self.status(), "mismatch")

    def test_wrong_asset_code_is_rejected(self):
        self.invoice["asset"]["code"] = "USD"
        self.assertEqual(self.status(), "mismatch")

    def test_one_stroop_difference_is_rejected(self):
        self.invoice["amount"] = "25.0000001"
        self.assertEqual(self.status(), "mismatch")

    def test_numerically_equal_decimal_strings_match(self):
        self.invoice["amount"] = "25"
        self.assertEqual(self.status(), "matched")

    def test_wrong_payer_not_rescued_by_transaction_source(self):
        self.invoice["payer"] = OTHER
        self.assertEqual(self.status(), "mismatch")

    def test_wrong_recipient_is_rejected(self):
        self.invoice["recipient"] = OTHER
        self.assertEqual(self.status(), "mismatch")

    def test_native_xlm_matches(self):
        self.invoice["asset"] = {"type": "native"}
        self.op["asset_type"] = "native"
        self.op.pop("asset_code")
        self.op.pop("asset_issuer")
        self.assertEqual(self.status(), "matched")

    def test_issued_xlm_is_not_native_xlm(self):
        self.invoice["asset"] = {"type": "native"}
        self.op.update(asset_type="credit_alphanum4", asset_code="XLM")
        self.assertEqual(self.status(), "mismatch")

    def test_wrong_network_is_unavailable_not_proof_of_nonpayment(self):
        self.evidence["network"] = "public"
        self.assertEqual(self.status(), "unavailable")

    def test_not_found_and_network_errors_are_unavailable(self):
        for kind in ("not_found", "network_error", "http_error", "wrong_network"):
            with self.subTest(kind=kind):
                self.evidence["transactions"][TX] = {"error": {"kind": kind}}
                self.assertEqual(self.status(), "unavailable")

    def test_missing_transaction_is_unavailable(self):
        self.evidence["transactions"].clear()
        self.assertEqual(self.status(), "unavailable")

    def test_failed_or_truthy_nonboolean_transaction_is_rejected(self):
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                self.tx["successful"] = value
                self.assertNotEqual(self.status(), "matched")

    def test_failed_or_truthy_nonboolean_operation_is_rejected(self):
        for value in (False, "true", 1, None):
            with self.subTest(value=value):
                self.op["transaction_successful"] = value
                self.assertNotEqual(self.status(), "matched")

    def test_wrong_hashes_are_rejected(self):
        self.tx["hash"] = "b" * 64
        self.assertEqual(self.status(), "mismatch")
        self.tx["hash"] = TX
        self.op["transaction_hash"] = "b" * 64
        self.assertEqual(self.status(), "mismatch")

    def test_unsupported_operation_type_is_rejected(self):
        for op_type in ("path_payment_strict_receive", "path_payment_strict_send", "create_account", "invoke_host_function"):
            with self.subTest(op_type=op_type):
                self.op["type"] = op_type
                self.assertEqual(self.status(), "mismatch")

    def test_inconsistent_numeric_payment_type_is_unavailable(self):
        for value in (0, True, "1", 2):
            with self.subTest(value=value):
                self.op["type_i"] = value
                self.assertEqual(self.status(), "unavailable")

    def test_muxed_zero_subaccount_is_rejected(self):
        self.op["to_muxed_id"] = "0"
        self.assertEqual(self.status(), "mismatch")

    def test_memo_raw_bytes_override_misleading_display(self):
        self.tx["memo_bytes"] = base64.b64encode(b"another-bounty").decode("ascii")
        self.assertEqual(self.tx["memo"], self.invoice["memo"]["value"])
        self.assertEqual(self.status(), "mismatch")

    def test_matching_memo_bytes_do_not_depend_on_display_string(self):
        self.tx["memo"] = "untrusted display"
        self.assertEqual(self.status(), "matched")

    def test_missing_or_invalid_raw_memo_is_unavailable(self):
        del self.tx["memo_bytes"]
        self.assertEqual(self.status(), "unavailable")
        for value in ("not-base64!", None, [], 42):
            with self.subTest(value=value):
                self.tx["memo_bytes"] = value
                self.assertEqual(self.status(), "unavailable")

    def test_memo_whitespace_is_not_trimmed(self):
        self.invoice["memo"]["value"] = "bounty-42 "
        self.assertEqual(self.status(), "mismatch")

    def test_memo_type_is_enforced(self):
        self.tx["memo_type"] = "id"
        self.assertEqual(self.status(), "mismatch")

    def test_id_memo_is_uint64_numeric_not_float(self):
        self.invoice["memo"] = {"type": "id", "value": "00018446744073709551615"}
        self.tx.update(memo_type="id", memo="18446744073709551615")
        self.tx.pop("memo_bytes")
        self.assertEqual(self.status(), "matched")
        self.tx["memo"] = "18446744073709551614"
        self.assertEqual(self.status(), "mismatch")

    def test_none_memo_rejects_unexpected_bytes(self):
        self.invoice["memo"] = {"type": "none"}
        self.tx.update(memo_type="none")
        self.tx.pop("memo")
        self.assertEqual(self.status(), "mismatch")
        self.tx.pop("memo_bytes")
        self.assertEqual(self.status(), "matched")

    def test_timestamp_bounds_are_inclusive(self):
        self.assertEqual(self.status(), "matched")
        self.invoice["not_before"] = "2026-12-14T23:00:00+03:00"
        self.assertEqual(self.status(), "matched")

    def test_old_payment_and_late_payment_are_rejected(self):
        self.invoice["not_before"] = "2026-12-14T20:00:01Z"
        self.invoice.pop("not_after")
        self.assertEqual(self.status(), "mismatch")
        self.invoice.pop("not_before")
        self.invoice["not_after"] = "2026-12-14T19:59:59Z"
        self.assertEqual(self.status(), "mismatch")

    def test_missing_or_inconsistent_operation_time_is_unavailable(self):
        del self.op["created_at"]
        self.assertEqual(self.status(), "unavailable")
        self.op["created_at"] = "2026-12-14T20:00:01Z"
        self.assertEqual(self.status(), "unavailable")

    def test_incomplete_operation_page_is_unavailable(self):
        self.tx["operation_count"] = 2
        self.assertEqual(self.status(), "unavailable")

    def test_duplicate_operation_ids_cannot_be_used(self):
        second = copy.deepcopy(self.op)
        second["id"] = "000" + self.op["id"]
        self.entry["operations"].append(second)
        self.tx["operation_count"] = 2
        self.assertEqual(self.status(), "unavailable")

    def test_multiple_matching_operations_require_explicit_selection(self):
        second = copy.deepcopy(self.op)
        second["id"] = "26843277638397954"
        self.entry["operations"].append(second)
        self.tx["operation_count"] = 2
        self.assertEqual(self.status(), "ambiguous")
        self.invoice["operation_id"] = second["id"]
        self.assertEqual(self.status(), "matched")

    def test_requested_operation_cannot_fall_back_to_another(self):
        self.invoice["operation_id"] = "999"
        self.assertEqual(self.status(), "mismatch")

    def test_one_operation_cannot_satisfy_two_invoices(self):
        second = copy.deepcopy(self.invoice)
        second["id"] = "other-bounty"
        self.manifest["invoices"].append(second)
        report = reconcile(self.manifest, self.evidence)
        self.assertEqual([row["status"] for row in report["results"]], ["reused_operation"] * 2)

    def test_reuse_is_detected_across_hash_aliases(self):
        other_hash = "b" * 64
        second = copy.deepcopy(self.invoice)
        second.update(id="alias-claim", transaction_hash=other_hash)
        other_entry = copy.deepcopy(self.entry)
        other_entry["transaction"]["hash"] = other_hash
        other_entry["operations"][0]["transaction_hash"] = other_hash
        self.manifest["invoices"].append(second)
        self.evidence["transactions"][other_hash] = other_entry
        report = reconcile(self.manifest, self.evidence)
        self.assertEqual(report["summary"]["reused_operation"], 2)

    def test_fee_bump_is_explicitly_unsupported(self):
        self.tx["fee_bump_transaction"] = {"hash": "b" * 64}
        self.assertEqual(self.status(), "unavailable")

    def test_inputs_are_not_mutated(self):
        manifest, evidence = copy.deepcopy(self.manifest), copy.deepcopy(self.evidence)
        reconcile(self.manifest, self.evidence)
        self.assertEqual(self.manifest, manifest)
        self.assertEqual(self.evidence, evidence)

    def test_offline_snapshot_is_never_labelled_live(self):
        report = reconcile(self.manifest, self.evidence)
        self.assertEqual(report["mode"], "offline")
        self.assertIn("untrusted", report["warning"])


class ManifestValidationTests(unittest.TestCase):
    def setUp(self):
        self.manifest, _ = fixtures()
        self.invoice = self.manifest["invoices"][0]

    def test_amount_rejects_float_exponent_nan_negative_zero_and_precision_loss(self):
        for amount in (25, 25.0, "1e2", "NaN", "Infinity", "-1", "0", "-0", "1.00000001", "922337203685.4775808"):
            with self.subTest(amount=amount):
                self.invoice["amount"] = amount
                with self.assertRaises(ValueError):
                    validate_manifest(self.manifest)

    def test_largest_representable_amount_is_valid(self):
        self.invoice["amount"] = "922337203685.4775807"
        validate_manifest(self.manifest)

    def test_strkey_checksum_required(self):
        self.invoice["recipient"] = RECIPIENT[:-1] + "B"
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_self_payment_is_not_a_payout(self):
        self.invoice["recipient"] = self.invoice["payer"]
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_text_memo_limit_counts_utf8_bytes(self):
        self.invoice["memo"]["value"] = "я" * 14
        validate_manifest(self.manifest)
        self.invoice["memo"]["value"] += "я"
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_empty_text_reference_is_rejected(self):
        self.invoice["memo"]["value"] = ""
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_memo_id_must_fit_uint64(self):
        self.invoice["memo"] = {"type": "id", "value": "18446744073709551616"}
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_timezones_required(self):
        self.invoice["not_before"] = "2026-12-14T20:00:00"
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_unknown_fields_are_rejected(self):
        self.invoice["ammount"] = "25"
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_invoice_ids_unique(self):
        self.manifest["invoices"].append(copy.deepcopy(self.invoice))
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_boolean_version_is_not_integer_version(self):
        self.manifest["version"] = True
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)

    def test_empty_manifest_cannot_report_success(self):
        self.manifest["invoices"] = []
        with self.assertRaises(ValueError):
            validate_manifest(self.manifest)


if __name__ == "__main__":
    unittest.main()
