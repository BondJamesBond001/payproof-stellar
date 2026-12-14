import unittest
from http.client import IncompleteRead
from unittest.mock import patch

from payproof.client import ENDPOINTS, PASSPHRASES, FetchError, _get_json, collect_evidence, decode_json
from test_core import TX, fixtures


class ClientTests(unittest.TestCase):
    def test_deduplicates_fetches_and_requests_full_page(self):
        manifest, snapshot = fixtures()
        second = dict(manifest["invoices"][0], id="second")
        manifest["invoices"].append(second)
        calls = []

        def fake(url):
            calls.append(url)
            if url == ENDPOINTS["testnet"]:
                return {"network_passphrase": PASSPHRASES["testnet"]}
            if "/operations?" in url:
                # A next link is normal even when the current page is complete.
                return {"_embedded": {"records": snapshot["transactions"][TX]["operations"]},
                        "_links": {"next": {"href": "https://untrusted.invalid/ignored"}}}
            return snapshot["transactions"][TX]["transaction"]

        evidence = collect_evidence(manifest, get_json=fake)
        self.assertEqual(len(calls), 3)
        self.assertTrue(calls[2].endswith("/operations?limit=200&order=asc"))
        self.assertEqual(len(evidence["transactions"]), 1)

    def test_wrong_network_stops_before_transaction_fetch(self):
        manifest, _ = fixtures()
        calls = []

        def fake(url):
            calls.append(url)
            return {"network_passphrase": PASSPHRASES["public"]}

        evidence = collect_evidence(manifest, get_json=fake)
        self.assertEqual(len(calls), 1)
        self.assertEqual(evidence["transactions"][TX]["error"]["kind"], "wrong_network")

    def test_http_404_is_recorded_as_unavailable_evidence(self):
        manifest, _ = fixtures()

        def fake(url):
            if url == ENDPOINTS["testnet"]:
                return {"network_passphrase": PASSPHRASES["testnet"]}
            raise FetchError("not_found", "Horizon returned HTTP 404")

        evidence = collect_evidence(manifest, get_json=fake)
        self.assertEqual(evidence["transactions"][TX]["error"]["kind"], "not_found")

    def test_malformed_embedded_data_does_not_crash(self):
        manifest, snapshot = fixtures()
        for embedded in (None, [], "invalid", {}, {"records": {}}):
            with self.subTest(embedded=embedded):
                def fake(url):
                    if url == ENDPOINTS["testnet"]:
                        return {"network_passphrase": PASSPHRASES["testnet"]}
                    if "/operations?" in url:
                        return {"_embedded": embedded}
                    return snapshot["transactions"][TX]["transaction"]
                evidence = collect_evidence(manifest, get_json=fake)
                self.assertEqual(evidence["transactions"][TX]["error"]["kind"], "invalid_response")

    def test_ambiguous_and_nonfinite_json_is_rejected(self):
        for raw in ('{"a":1,"a":2}', '{"x":NaN}', '{"x":Infinity}', '[]'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    decode_json(raw)

    def test_deep_json_returns_controlled_input_error(self):
        with self.assertRaisesRegex(ValueError, "nesting"):
            decode_json('{"x":' + '[' * 5000 + '0' + ']' * 5000 + '}')

    def test_truncated_http_body_becomes_fetch_error(self):
        with patch("payproof.client.build_opener") as factory:
            response = factory.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = IncompleteRead(b"{", 10)
            with self.assertRaises(FetchError) as caught:
                _get_json(ENDPOINTS["testnet"])
        self.assertEqual(caught.exception.kind, "network_error")


if __name__ == "__main__":
    unittest.main()
