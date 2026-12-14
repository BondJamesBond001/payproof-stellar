import contextlib
import io
import json
import unittest
from unittest.mock import patch

from payproof.__main__ import main
from test_core import fixtures


class CommandLineTests(unittest.TestCase):
    def test_offline_never_calls_network_or_labels_report_live(self):
        manifest, evidence = fixtures()
        stdout = io.StringIO()
        with patch("payproof.__main__.read_json", side_effect=[manifest, evidence]), \
             patch("payproof.__main__.collect_evidence") as fetch, \
             contextlib.redirect_stdout(stdout):
            code = main(["check", "manifest.json", "--offline", "evidence.json", "--json"])
        fetch.assert_not_called()
        self.assertEqual(code, 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["source"]["kind"], "untrusted_snapshot")
        self.assertEqual(report["mode"], "offline")
        self.assertEqual(len(report["evidence_sha256"]), 64)

    def test_live_uses_collector_and_reports_source(self):
        manifest, evidence = fixtures()
        stdout = io.StringIO()
        with patch("payproof.__main__.read_json", return_value=manifest), \
             patch("payproof.__main__.collect_evidence", return_value=evidence) as fetch, \
             contextlib.redirect_stdout(stdout):
            code = main(["check", "manifest.json", "--json"])
        fetch.assert_called_once_with(manifest)
        self.assertEqual(code, 0)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["source"]["url"], "https://horizon-testnet.stellar.org")

    def test_mismatch_returns_one_for_ci(self):
        manifest, evidence = fixtures()
        manifest["invoices"][0]["amount"] = "26"
        with patch("payproof.__main__.read_json", side_effect=[manifest, evidence]), \
             contextlib.redirect_stdout(io.StringIO()):
            code = main(["check", "manifest.json", "--offline", "evidence.json"])
        self.assertEqual(code, 1)

    def test_bad_input_returns_two_with_no_network_calls(self):
        with patch("payproof.__main__.read_json", side_effect=ValueError("bad JSON")), \
             patch("payproof.__main__.collect_evidence") as fetch, \
             contextlib.redirect_stderr(io.StringIO()):
            code = main(["check", "bad.json"])
        fetch.assert_not_called()
        self.assertEqual(code, 2)

    def test_existing_input_cannot_be_overwritten(self):
        # A real tracked file, so this check runs before either a read or a fetch.
        with patch("payproof.__main__.collect_evidence") as fetch, \
             contextlib.redirect_stderr(io.StringIO()):
            code = main(["check", "pyproject.toml", "--output", "pyproject.toml"])
        self.assertEqual(code, 2)
        fetch.assert_not_called()

    def test_malicious_terminal_control_in_id_is_escaped(self):
        manifest, evidence = fixtures()
        manifest["invoices"][0]["id"] = "\x1b[2Jspoof"
        stdout = io.StringIO()
        with patch("payproof.__main__.read_json", side_effect=[manifest, evidence]), \
             contextlib.redirect_stdout(stdout):
            self.assertEqual(main(["check", "x", "--offline", "y"]), 0)
        self.assertNotIn("\x1b", stdout.getvalue())
        self.assertIn("\\u001b", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
