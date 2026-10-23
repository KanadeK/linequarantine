"""No record contents are emitted to the console."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .core import DEFAULT_MAX_LINE, BundleError, reconstruct, split_file, verify_bundle


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Quarantine JSONL records losslessly with a verified byte ledger."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    split = commands.add_parser("split", help="Create a new private output directory")
    split.add_argument("input", type=Path)
    split.add_argument("--output", type=Path, required=True)
    split.add_argument("--max-line-bytes", type=int, default=DEFAULT_MAX_LINE)
    verify = commands.add_parser(
        "verify", help="Verify artifact hashes, offsets and full byte accounting"
    )
    verify.add_argument("bundle", type=Path)
    rebuild = commands.add_parser("reconstruct", help="Recover the original bytes into a new file")
    rebuild.add_argument("bundle", type=Path)
    rebuild.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "split":
            receipt = split_file(args.input, args.output, max_line_bytes=args.max_line_bytes)
            print(
                json.dumps(
                    {"completed": True, "source": receipt["source"], "counts": receipt["counts"]},
                    sort_keys=True,
                )
            )
            return 1 if receipt["counts"]["rejected"] else 0
        summary = (
            verify_bundle(args.bundle)
            if args.command == "verify"
            else reconstruct(args.bundle, args.output)
        )
        print(json.dumps(summary, sort_keys=True))
        return 0
    except (BundleError, OSError) as exc:
        print("linequarantine: " + json.dumps(str(exc), ensure_ascii=True), file=sys.stderr)
        return 2
