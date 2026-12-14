"""Read public Horizon data. This module cannot sign or submit transactions."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from http.client import HTTPException
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .core import validate_manifest

ENDPOINTS = {
    "testnet": "https://horizon-testnet.stellar.org",
    "public": "https://horizon.stellar.org",
}
PASSPHRASES = {
    "testnet": "Test SDF Network ; September 2015",
    "public": "Public Global Stellar Network ; September 2015",
}
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def _unique_pairs(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON number: {value}")


def decode_json(data: bytes | str) -> dict:
    """Reject ambiguous JSON, non-finite numbers and non-object roots."""
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    try:
        result = json.loads(
            data, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting is too deep") from exc
    if not isinstance(result, dict):
        raise ValueError("JSON root must be an object")
    return result


class FetchError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(url: str) -> dict:
    request = Request(
        url, headers={"Accept": "application/json", "User-Agent": "PayProof/0.1.0"}
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=20) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise FetchError("invalid_response", "Horizon response exceeds size limit")
            return decode_json(data)
    except HTTPError as exc:
        kind = "not_found" if exc.code == 404 else "http_error"
        raise FetchError(kind, f"Horizon returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, HTTPException) as exc:
        raise FetchError("network_error", "Could not read Horizon over HTTPS") from exc
    except (ValueError, UnicodeError) as exc:
        raise FetchError("invalid_response", "Horizon returned invalid JSON") from exc


def collect_evidence(
    manifest: dict, *, get_json: Callable[[str], dict] = _get_json
) -> dict:
    """Fetch each unique transaction once, with all operations, from official Horizon.

    Endpoints are fixed by the validated network. Never follow URLs supplied in
    manifests or responses. A missing/pruned transaction is unavailable evidence,
    never proof of non-payment. Root passphrase guards against wrong-network data.
    """
    validate_manifest(manifest)
    network = manifest["network"]
    base = ENDPOINTS[network]
    hashes = list(dict.fromkeys(row["transaction_hash"] for row in manifest["invoices"]))
    evidence = {
        "version": 1,
        "network": network,
        "horizon_url": base,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "transactions": {},
    }
    try:
        root = get_json(base)
        if root.get("network_passphrase") != PASSPHRASES[network]:
            raise FetchError("wrong_network", "Horizon network passphrase does not match")
    except FetchError as exc:
        evidence["transactions"] = {
            tx_hash: {"error": {"kind": exc.kind, "message": str(exc)}}
            for tx_hash in hashes
        }
        return evidence

    for tx_hash in hashes:
        try:
            transaction = get_json(f"{base}/transactions/{tx_hash}")
            page = get_json(f"{base}/transactions/{tx_hash}/operations?limit=200&order=asc")
            embedded = page.get("_embedded")
            records = embedded.get("records") if isinstance(embedded, dict) else None
            if not isinstance(records, list):
                raise FetchError("invalid_response", "Horizon operation records are missing")
            evidence["transactions"][tx_hash] = {
                "transaction": transaction,
                "operations": records,
            }
        except FetchError as exc:
            evidence["transactions"][tx_hash] = {
                "error": {"kind": exc.kind, "message": str(exc)}
            }
    return evidence
