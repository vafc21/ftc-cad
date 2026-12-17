"""The `ftccad-server` command: add and remove laptops."""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Mapping, Sequence

from .config import DB_NAME, ConfigError, data_dir_from_env
from .store import NameInUse, Store


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ftccad-server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("add-laptop", help="let a laptop connect; prints its key once").add_argument("name")
    sub.add_parser("remove-laptop", help="stop a laptop's key from working").add_argument("name")
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        store = Store(data_dir_from_env(env) / DB_NAME)
        if args.command == "add-laptop":
            key = store.add_laptop(args.name)
            print(f"Key for {args.name}: {key}")
            print("This key won't be shown again.")
        elif store.remove_laptop(args.name):
            print(f"Removed {args.name}. Its key no longer works.")
        else:
            print(f"No laptop named {args.name} is active.", file=sys.stderr)
            return 1
    except (ConfigError, NameInUse, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Could not use the data folder: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
