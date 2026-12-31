#!/usr/bin/env python3
from pathlib import Path

from doost import __version__ as doost_version
from doost.util import build_launcher_parser

# PEP 810: Textual, SQLAlchemy and DuckDB load only when the app starts, so `--version` and `--help` stay fast.
lazy from doost.tui import DoostanApp


def main() -> None:
    args = build_launcher_parser().parse_args()

    if args.version:
        print(f"Current version: {doost_version}")
        return

    DoostanApp(Path(args.db_path).expanduser()).run()


if __name__ == "__main__":
    main()
