"""Command line: `python -m taxcode_rates build` or `python -m taxcode_rates fetch`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .build import PublishError, build, format_findings
from .clerk import SourceError
from .config import OUTPUT
from .fetch import fetch_new_years


def main() -> int:
    parser = argparse.ArgumentParser(prog="taxcode_rates", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build_command = commands.add_parser("build", help="build, check and publish the table")
    build_command.add_argument("--out", type=Path, default=OUTPUT, help="output folder")
    fetch_command = commands.add_parser("fetch", help="download new years from the Clerk's site")
    fetch_command.add_argument(
        "--refresh", action="store_true", help="also download years we already have"
    )
    arguments = parser.parse_args()
    try:
        if arguments.command == "fetch":
            for message in fetch_new_years(refresh=arguments.refresh):
                print(message)
            return 0
        counts, warnings = build(arguments.out)
    except (PublishError, SourceError) as error:
        print(f"NOT PUBLISHED. Nothing in output/ was changed.\n{error}", file=sys.stderr)
        return 1
    last = max(counts)
    print(f"Published {sum(counts.values()):,} rows for {min(counts)}-{last}.")
    print(f"{last} is provisional: it repeats {last - 1} until the Clerk publishes it.")
    if warnings:
        print(f"Warnings to review:\n{format_findings(warnings)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
