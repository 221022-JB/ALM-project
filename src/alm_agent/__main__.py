"""Run the synthetic example or fingerprint selected external sources."""

import argparse
import json
import os
from dataclasses import asdict
from datetime import date
from pathlib import Path

from .engine import summarize_balances
from .source_inventory import inventory_sources
from .synthetic import SyntheticBalanceAdapter


def run_demo() -> None:
    adapter = SyntheticBalanceAdapter()
    for as_of_date in (date(2025, 1, 30), date(2025, 1, 31)):
        summary = summarize_balances(adapter.load_snapshot(as_of_date))
        print(f"{summary.as_of_date} | {summary.data_kind.value} | {summary.methodology_version}")
        for total in summary.totals:
            print(f"  {total.currency} assets={total.assets} liabilities={total.liabilities} net={total.net}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    inventory = commands.add_parser("inventory", help="fingerprint selected external files")
    inventory.add_argument("--root", type=Path, help="override ALM_SOURCE_ROOT")
    inventory.add_argument("paths", nargs="+", help="file paths relative to the external root")
    args = parser.parse_args()

    if args.command is None:
        run_demo()
        return

    configured_root = os.environ.get("ALM_SOURCE_ROOT")
    root = args.root or (Path(configured_root) if configured_root else None)
    if root is None or not root.is_absolute():
        inventory.error("set --root or ALM_SOURCE_ROOT to an absolute external directory")
    try:
        entries = inventory_sources(root, args.paths)
    except OSError as error:
        inventory.error(f"could not read selected source files ({error.strerror})")
    except ValueError as error:
        inventory.error(str(error))
    print(json.dumps({"schema_version": 1, "files": [asdict(entry) for entry in entries]}, indent=2))


if __name__ == "__main__":
    main()
