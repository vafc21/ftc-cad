"""The `ftccad-server` command: run the server, add and remove laptops, check the server, back it up."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import signal
import socket
import sqlite3
import sys
import traceback
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

from .adapters import Adapter, ClaudeAdapter, CodexAdapter
from .config import DB_NAME, ConfigError, Settings, backup_dir_from_env, data_dir_from_env
from .launch import Launcher, sudo_launcher
from .protocol import clean_text
from .share import ShareBook, _starts_again, shown
from .store import CLIS, LayoutNotKnown, NameInUse, Store, backup_database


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


def run_server(settings: Settings, adapters: Mapping[str, Adapter], launch: Launcher) -> None:
    """Runs until Ctrl+C or SIGTERM."""
    _set_up_logging()   # before the app is built
    from .app import create_app, serve   # not needed, and slow to load, for the other commands

    async def run() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await serve(create_app(settings, adapters, launch), settings, stop)

    asyncio.run(run())


# ---- limit: FTC CAD's share of each plan ----

PLAN_NAMES = {"claude": "Claude", "codex": "GPT"}
_PLAN_WORDS = {"claude": "claude", "gpt": "codex", "codex": "codex"}
_WINDOW_ORDER = {"week": 0, "month": 1, "day": 2, "session": 3, "other": 4}
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NOT_A_SHARE = "The share is a whole number from 0 to 100. Nothing was changed."


def _local_now() -> datetime:
    return datetime.now().astimezone()


def server_running(port: int = 8788) -> bool:
    """Something answers on 127.0.0.1:port within 1 second."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def moment(at: datetime, now: datetime) -> str:
    """In now's time zone, as the app writes it: "15:10", "Mon 9:00", "Mon 28 Dec 9:00" or "1 Jan"."""
    then = at.astimezone(now.tzinfo)
    clock = f"{then.hour}:{then.minute:02d}"
    if then.date() == now.date():
        return clock
    date = f"{then.day} {_MONTHS[then.month - 1]}"
    if abs(at - now) >= timedelta(days=7):
        return date
    # "Mon 9:00" on a Monday would read as this morning.
    return f"{_WEEKDAYS[then.weekday()]}{' ' + date if then.weekday() == now.weekday() else ''} {clock}"


def ago(seconds: float) -> str:
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    hours = int(seconds // 3600)
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def _short_names() -> dict[str, str]:
    """{model id: "Fable"}, as the app's list shows them; empty if the list can't be read."""
    from .models import load_models
    try:
        return {model.id: next((w for w in reversed(model.label.split()) if not re.search(r"\d", w)), model.label)
                for model in load_models()}
    except ConfigError:
        return {}


def _window_name(window: str, model: str | None, resets_at: datetime | None, now: datetime, names: dict) -> str:
    base = {"week": "this week", "month": "this month", "day": "today", "other": "other limit"}.get(window)
    if base is None:
        base = "5 hours" + (f", until {moment(resets_at, now)}" if resets_at else "")
    return base + (f", {names.get(model, model)}" if model else "")


def _books(store: Store) -> dict[str, ShareBook | None | Exception]:
    """Each plan's book; None if it was never read, the error if the saved one can't be read."""
    books = {}
    for cli in CLIS:
        try:
            saved = store.load_book(cli)
            if saved is not None and not isinstance(saved, dict):
                raise ValueError("not a book")
            books[cli] = ShareBook(saved) if saved else None
        except Exception as error:   # the server starts a new count at its next start
            books[cli] = error
    return books


def limit_table(store: Store, now: datetime, running: bool) -> str:
    """What `ftccad-server limit` shows. Times are in now's time zone."""
    books = _books(store)
    names = _short_names()
    readings = [last[0] for book in books.values()
                if isinstance(book, ShareBook) and (last := book.last_reading()) is not None]
    lines = ["FTC CAD may use part of each limit of your plans. Only FTC CAD's jobs count."]
    if not running:
        lines.append(f"The server is not running: these counts are from {moment(max(readings), now)}."
                     if readings else "The server is not running.")
    elif readings:
        lines.append(f"Checked {ago(max(0.0, (now - max(readings)).total_seconds()))}.")
    lines.append("")
    for cli in CLIS:
        share, book, label = store.get_share(cli), books[cli], PLAN_NAMES[cli]
        lines.append(f"{label:<10}share {share}%")
        if share == 0:
            lines.append(f"  FTC CAD may not use {label} (share set to 0).")
        elif isinstance(book, Exception):
            lines.append("  FTC CAD's use can't be shown yet: its saved counts could not be read. "
                         "The server starts a new count.")
        elif book is None or not (counts := book.current(now)):
            lines.append("  Not read yet.")
        else:
            for count in sorted(counts, key=lambda c: (_WINDOW_ORDER[c.window], c.model is not None, c.model or "")):
                resets = datetime.fromisoformat(count.resets_at) if count.resets_at else None
                name = _window_name(count.window, count.model, resets, now, names)
                row = f"  {name:<25}FTC CAD used {shown(count.used):>2} of {share}"
                if count.window in ("week", "month") and resets is not None and resets > now:
                    row += f"   starts again {moment(resets, now)}"
                lines.append(row)
    lines += ["", "Change it:   sudo ftccad-server limit 50           (both plans)",
              "             sudo ftccad-server limit claude 60    (one plan)"]
    return "\n".join(lines) + "\n"


def _over(store: Store, cli: str, percent: int, now: datetime) -> str | None:
    """A sentence if the plan has already used the new share in some window, else None."""
    book = _books(store)[cli]
    if not isinstance(book, ShareBook) or percent >= 100:
        return None
    used_up = [count for count in book.current(now) if count.used >= percent]
    if not used_up:
        return None
    # the one that starts again last, as a refused job names; of equals, the plan's own
    count = max(used_up, key=lambda c: (_starts_again(c), c.model is None))
    label, names = PLAN_NAMES[cli], _short_names()
    resets = datetime.fromisoformat(count.resets_at) if count.resets_at else None
    of = f" of {names.get(count.model, count.model)}" if count.model else ""
    if count.window == "session":
        when = "in the 5 hours" + (f" until {moment(resets, now)}" if resets else "")
    else:
        when = {"week": "this week", "month": "this month", "day": "today", "other": "in another limit"}[count.window]
    amount = shown(count.used)
    compare = f"all of its {percent}" if amount == percent else f"more than {percent}"
    until = moment(resets, now) if resets else "the share is raised"
    return f"{label} has already used {amount}{of} {when}, {compare}: no {label} job starts until {until}."


def _limit(store: Store, words: list[str]) -> int:
    """`limit`, `limit 50`, `limit claude 60`. Errors change nothing."""
    words = [clean_text(word).strip() for word in words]
    if not words:
        print(limit_table(store, _local_now(), server_running()), end="")
        return 0
    if len(words) > 2:
        raise ValueError("Too many arguments: use limit, limit PERCENT or limit PLAN PERCENT. Nothing was changed.")
    plan = None
    if len(words) == 2 or not re.fullmatch(r"[-+]?[0-9.]+", words[0]):   # a plan name, or not a number at all
        plan = _PLAN_WORDS.get(words[0].lower())
        if plan is None:
            raise ValueError(f"There is no plan called {words[0]}. Use claude or gpt. Nothing was changed.")
    text = words[-1] if len(words) == 2 or plan is None else None   # a plan alone has no share
    if text is None or not re.fullmatch(r"[0-9]{1,3}", text) or int(text) > 100:
        raise ValueError(_NOT_A_SHARE)
    percent, plans = int(text), ((plan,) if plan else CLIS)
    for cli in plans:
        store.set_share(cli, percent)
    labels = [PLAN_NAMES[cli] for cli in plans]
    who = " and ".join(labels)
    if percent == 0:
        print(f"{who}: FTC CAD may not use {' or '.join(labels)} now (share set to 0).")
        return 0
    print(f"{who}: FTC CAD may now use {percent}% of each limit."
          + (" The next job follows it; a running job is not stopped." if plan else ""))
    for cli in plans:
        if sentence := _over(store, cli, percent, _local_now()):
            print(sentence)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ftccad-server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the server until it is stopped")
    sub.add_parser("add-laptop", help="let a laptop connect; prints its key once").add_argument("name")
    sub.add_parser("remove-laptop", help="stop a laptop's key from working").add_argument("name")
    doctor = sub.add_parser("doctor", help="check that the installed server is ready; exit code 0 if it is")
    runs = doctor.add_mutually_exclusive_group()
    runs.add_argument("--live", action="store_true",
                      help="also send one small request to each AI program (about 7 minutes; uses the plans a "
                           "little; needs the server stopped)")
    runs.add_argument("--trial", action="store_true",
                      help="also run the first tests of helpers in a run (about 10 minutes; uses the plans a "
                           "little; needs the server stopped)")
    limit = sub.add_parser("limit", help="show how much of each plan's limits FTC CAD may use, or change it")
    limit.add_argument("words", nargs="*", metavar="[PLAN] [PERCENT]",
                       help="PERCENT alone sets both plans; PLAN (claude or gpt) and PERCENT sets one")
    sub.add_parser("backup", help="save a checked copy of the database; the last 14 are kept")
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args = _parser().parse_args(argv)
    env = os.environ if env is None else env
    try:
        if args.command == "serve":
            settings = Settings.from_env(env)
            from .lockdown import MCP_PORT
            if settings.mcp_port != MCP_PORT:   # run-cli gives the programs our tools only there (R69)
                raise ConfigError(f"FTCCAD_MCP_PORT must be {MCP_PORT}: run-cli always gives the AI programs "
                                  f"our tools on that port.")
            run_server(settings, {"claude": ClaudeAdapter(), "codex": CodexAdapter(settings.mcp_port)}, sudo_launcher())
            return 0
        if args.command == "doctor":
            from . import doctor
            _set_up_logging()
            if args.trial:
                return doctor.main(env, live=False, trial=True)
            return doctor.main(env, live=args.live)
        db_path = data_dir_from_env(env) / DB_NAME
        if args.command == "backup":
            if not db_path.exists():   # do not make one just to copy it
                print("No database yet: nothing to back up.")
                return 0
            print(f"Saved {backup_database(db_path, backup_dir_from_env(env), datetime.now(UTC))}.")
            return 0
        if args.command == "limit":
            return _limit(Store(db_path), args.words)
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
    except (ConfigError, NameInUse, LayoutNotKnown, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Could not open the server data: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
