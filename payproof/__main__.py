"""Command-line interface. Run from this repository: python -m payproof --help."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .client import ENDPOINTS, collect_evidence, decode_json
from .core import reconcile, validate_manifest

MAX_FILE_BYTES = 16 * 1024 * 1024


def read_json(path: Path) -> dict:
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"File exceeds {MAX_FILE_BYTES} bytes: {path.name}")
    return decode_json(data)


def digest(value: dict) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def dump_json(path: Path, value: dict) -> None:
    # Exclusive creation protects existing inputs, previous reports and artifacts.
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, indent=2, ensure_ascii=True) + "\n")


def render_table(report: dict) -> str:
    mode = "LIVE HORIZON OBSERVATION" if report["mode"] == "live" else "OFFLINE SNAPSHOT"
    lines = [f"PayProof {__version__} | {report['network']} | {mode}", ""]
    for row in report["results"]:
        # JSON encoding prevents invoice IDs or provider fields injecting terminal controls.
        invoice_id = json.dumps(row["invoice_id"], ensure_ascii=True)
        lines.append(f"{row['status'].upper():<18} {invoice_id}")
        for reason in row["reasons"]:
            lines.append("  " + json.dumps(reason, ensure_ascii=True))
        if row.get("operation_id"):
            lines.append(f"  operation: {row['operation_id']}")
    summary = report["summary"]
    lines.extend(["", f"Matched: {summary['matched']}/{summary['total']}", report["warning"]])
    lines.append("A matching historic payment is not a wallet balance or proof of current funds.")
    if report["network"] == "testnet":
        lines.append("TESTNET ONLY: tokens have no monetary value and are not earnings.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="payproof", description="Reconcile a Stellar payout manifest without wallet keys."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Compare invoices with exact classic payment operations")
    check.add_argument("manifest", type=Path)
    check.add_argument("--offline", type=Path, help="Untrusted saved evidence; performs no network calls")
    check.add_argument("--json", action="store_true", help="Emit a machine-readable report to stdout")
    check.add_argument("--output", type=Path, help="Save report JSON to a NEW file")
    check.add_argument("--save-evidence", type=Path, help="Save live Horizon evidence to a NEW file")
    args = parser.parse_args(argv)
    if args.offline and args.save_evidence:
        parser.error("--save-evidence is only available for live checks")

    try:
        # Fail before any network request if an output would clobber a file or
        # the two output destinations name the same path.
        destinations = [path for path in (args.output, args.save_evidence) if path]
        if len({path.resolve() for path in destinations}) != len(destinations):
            raise ValueError("Report and evidence must use different output paths")
        for path in destinations:
            if path.exists():
                raise ValueError(f"Output already exists; choose a new path: {path.name}")
            if not path.parent.is_dir():
                raise ValueError(f"Output directory does not exist: {path.parent}")

        manifest = read_json(args.manifest)
        validate_manifest(manifest)
        evidence = read_json(args.offline) if args.offline else collect_evidence(manifest)
        mode = "offline" if args.offline else "live"
        report = reconcile(manifest, evidence, mode=mode)
        report["generated_at"] = datetime.now(timezone.utc).isoformat()
        report["manifest_sha256"] = digest(manifest)
        report["evidence_sha256"] = digest(evidence)
        report["source"] = (
            {"kind": "untrusted_snapshot"}
            if args.offline
            else {"kind": "official_horizon_https", "url": ENDPOINTS[manifest["network"]]}
        )
        if args.save_evidence:
            dump_json(args.save_evidence, evidence)
        if args.output:
            dump_json(args.output, report)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=True))
        else:
            print(render_table(report))
        return 0 if report["summary"]["matched"] == report["summary"]["total"] else 1
    except (OSError, ValueError, UnicodeError) as exc:
        print("payproof: " + json.dumps(str(exc), ensure_ascii=True), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("payproof: interrupted; no final report produced", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
