"""The `ftccad-server` command: run the server, add and remove laptops."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sqlite3
import sys
import traceback
from collections.abc import Mapping, Sequence

from .adapters import Adapter, ClaudeAdapter, CodexAdapter
from .config import DB_NAME, ConfigError, Settings, data_dir_from_env
from .launch import local_launcher
from .protocol import clean_text
from .store import NameInUse, Store


class LogFormat(logging.Formatter):
    """Says where an error happened, never its text: that could hold a message or a design."""

    def formatException(self, exc_info) -> str:
        return self._describe(exc_info[1])

    def _describe(self, error: BaseException) -> str:
        place = "".join(f" at {f.filename}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)[-1:])
        inside = getattr(error, "exceptions", ())   # of an ExceptionGroup
        return "; ".join([type(error).__name__ + place, *map(self._describe, inside)])


def _set_up_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(LogFormat("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.WARNING, handlers=[handler])   # DEBUG would show whole messages
    logging.getLogger("ftccad_server").setLevel(logging.INFO)


def run_server(settings: Settings, adapters: Mapping[str, Adapter]) -> None:
    """Runs until Ctrl+C or SIGTERM."""
    _set_up_logging()   # before the app is built
    from .app import create_app, serve   # not needed, and slow to load, for the other commands

    async def run() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await serve(create_app(settings, adapters, local_launcher), settings, stop)

    asyncio.run(run())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ftccad-server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the server until it is stopped")
    sub.add_parser("add-laptop", help="let a laptop connect; prints its key once").add_argument("name")
    sub.add_parser("remove-laptop", help="stop a laptop's key from working").add_argument("name")
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.command == "serve":
            settings = Settings.from_env(env)
            run_server(settings, {"claude": ClaudeAdapter(), "codex": CodexAdapter(settings.mcp_port)})
            return 0
        db_path = data_dir_from_env(env) / DB_NAME
        name = clean_text(args.name).strip()   # Linux allows arguments that can't be printed
        if args.command == "add-laptop":
            key = Store(db_path).add_laptop(name)
            print(f"Key for {name}: {key}")
            print("This key won't be shown again.")
        elif db_path.exists() and Store(db_path).remove_laptop(name):
            print(f"Removed {name}. Its key no longer works.")
        else:  # no database yet means no laptops; do not create the folder just to say so
            print(f"No laptop named {name} is active.", file=sys.stderr)
            return 1
    except (ConfigError, NameInUse, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Could not open the server data: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
