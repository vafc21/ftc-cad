"""The `ftccad-server` command: run the server, the owner's team commands (invite, people, role, ai, rename,
remove-person, remove-laptop, owner), check the server, back it up."""
from __future__ import annotations

import argparse
import asyncio
import faulthandler
import logging
import os
import re
import signal
import socket
import sqlite3
import sys
import traceback
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from pathlib import Path

from . import people
from .adapters import Adapter, ClaudeAdapter, CodexAdapter
from .config import DB_NAME, ConfigError, Settings, backup_dir_from_env, data_dir_from_env, files_dir_of, parts_dir_of
from .files import backup_files
from .launch import Launcher, sudo_launcher
from .parts_db import PARTS_DB_NAME, backup_parts
from .protocol import clean_text
from .share import ShareBook, _starts_again, shown
from .store import CLIS, JETSON, LayoutNotKnown, NameInUse, Store, TeamRefused, backup_database
from .switch import Places
from .words import moment, row_name, window_words

log = logging.getLogger(__name__)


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


UPDATE_STOP_S = 30   # update.py waits longer than this, so a server that still runs then has said no
UPDATE_NOTE = Places().note   # there as long as update.py waits, and until its checks are over


def run_server(settings: Settings, adapters: Mapping[str, Adapter], launch: Launcher, vendors=None) -> None:
    """Runs until Ctrl+C or SIGTERM; or until SIGUSR1, if no job runs then (update.py, before it changes a program).
    `vendors`: see app.create_app."""
    _set_up_logging()   # before the app is built
    from .app import create_app, serve   # not needed, and slow to load, for the other commands

    is_for_update = False

    async def run() -> None:
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        app = create_app(settings, adapters, launch, vendors)

        def stop_for_update() -> None:
            nonlocal is_for_update
            if not app.state.jobs.close_if_idle():
                log.info("A job runs, so the server does not stop for an update.")
                return
            log.info("No job runs: the server stops for an update.")
            # Only if something hangs. The loop may be gone by then, and a thread may keep Python's lock, so this timer
            # is one that needs neither. It writes where each thread is (never what it reads) and ends the process
            # with exit code 1: then systemd starts the server again, whatever became of the update. With 0 only the
            # updater would, and it may have given up by then: it counts from its question, which a server that
            # hangs can hear late.
            faulthandler.dump_traceback_later(UPDATE_STOP_S, exit=True)
            is_for_update = True
            stop.set()

        asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, stop_for_update)
        if note := app.state.store.upgrade_note:   # this start took the database to a new layout
            log.info(note)
        await serve(app, settings, stop)

    asyncio.run(run())
    if is_for_update and _is_gone(UPDATE_NOTE):
        # The question was heard only after update.py had given up (the loop stood still), and it has seen a server
        # that runs. So nobody starts this one again but systemd, and only after a failure.
        log.warning("The update did not wait for this stop, so the server starts again.")
        sys.exit(1)


def _is_gone(path: Path) -> bool:
    """Only if that is sure: a stop that is told as a failure for nothing would keep every update from going on."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


# ---- limit: FTC CAD's share of each plan ----

PLAN_NAMES = {"claude": "Claude", "codex": "GPT"}
_PLAN_WORDS = {"claude": "claude", "gpt": "codex", "codex": "codex"}
_WINDOW_ORDER = {"week": 0, "month": 1, "day": 2, "session": 3, "other": 4}
_NAME_WIDTH = 25   # of a row's name, as in spec 3.4; a longer name gets one space more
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
    return row_name(window, names.get(model, model) if model else None, moment(resets_at, now) if resets_at else None)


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
    rows: list[tuple[str, str] | str] = []   # (name, what follows it), or a line as it is
    for cli in CLIS:
        share, book, label = store.get_share(cli), books[cli], PLAN_NAMES[cli]
        rows.append(f"{label:<10}share {share}%")
        if share == 0:
            rows.append(f"  FTC CAD may not use {label} (share set to 0).")
        elif isinstance(book, Exception):
            rows.append("  FTC CAD's use can't be shown yet: its saved counts could not be read. "
                        "The server starts a new count.")
        elif book is None or not (counts := book.current(now)):
            rows.append("  Not read yet.")
        else:
            for count in sorted(counts, key=lambda c: (_WINDOW_ORDER[c.window], c.model is not None, c.model or "")):
                resets = datetime.fromisoformat(count.resets_at) if count.resets_at else None
                name = _window_name(count.window, count.model, resets, now, names)
                row = f"FTC CAD used {shown(count.used):>2} of {share}"
                if count.window in ("week", "month") and resets is not None and resets > now:
                    row += f"   starts again {moment(resets, now)}"
                rows.append((name, row))
    width = max([_NAME_WIDTH, *(len(row[0]) + 1 for row in rows if isinstance(row, tuple))])
    lines += [row if isinstance(row, str) else f"  {row[0]:<{width}}{row[1]}" for row in rows]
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
    # A window for all models stops every job of the plan, one of a model only that model's jobs
    # (share.refusal), so the plan's own goes first. Of those, the one that starts again last, as a
    # refused job names.
    for_all = [count for count in used_up if count.model is None]
    count = max(for_all or used_up, key=_starts_again)
    label, names = PLAN_NAMES[cli], _short_names()
    resets = datetime.fromisoformat(count.resets_at) if count.resets_at else None
    model = names.get(count.model, count.model) if count.model else None
    of = f" of {model}" if model else ""
    when = window_words(count.window, moment(resets, now) if resets else None)
    amount = shown(count.used)
    compare = f"all of its {percent}" if amount == percent else f"more than {percent}"
    until = moment(resets, now) if resets else "the share is raised"
    return f"{label} has already used {amount}{of} {when}, {compare}: no {model or label} job starts until {until}."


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


# ---- the team: the owner's commands ----

ADD_LAPTOP_MOVED = 'Laptops now join with a code: sudo ftccad-server invite "NAME" --role builder'
NO_ADDRESS = "the Jetson's Tailscale address (tailscale ip -4)"
CHANGE_IT = """\
Change it:  sudo ftccad-server role "NAME" lead
            sudo ftccad-server ai "NAME" on
            sudo ftccad-server rename "NAME" "NEW NAME"
            sudo ftccad-server remove-person "NAME"
            sudo ftccad-server remove-laptop "LAPTOP"
See who changed what:  sudo ftccad-server people --changes
"""
_POSITION_WIDTH, _AI_WIDTH = 17, 8


def _open(db_path: Path) -> Store:
    """The store; the note of an update it just made is shown first, once."""
    store = Store(db_path)
    if store.upgrade_note:
        print(store.upgrade_note)
        print()
    return store


def _named(store: Store | None, typed: str) -> dict:
    """Someone on the team, by name, ignoring capitals."""
    person = store.person_named(typed) if store else None
    if person is None:
        raise ValueError(f"Nobody called {clean_text(typed).strip()} is on the team.")
    return person


def _a(position: str) -> str:
    return f"a {people.CLI_WORDS[position]}"


def _owner_name(store: Store, now: datetime) -> str | None:
    return next((person["name"] for person in store.team(now) if person["is_owner"]), None)


def _when(iso: str, now: datetime) -> datetime:
    return datetime.fromisoformat(iso).astimezone(now.tzinfo)


def people_table(store: Store, now: datetime) -> str:
    """What `ftccad-server people` shows. Times are in now's time zone."""
    team = store.team(now)
    if not team:
        return ('Nobody is on the team yet. Make the first mentor, who becomes the owner: '
                'sudo ftccad-server invite "NAME" --role mentor\n')
    owner = next((person["name"] for person in team if person["is_owner"]), None)
    lines = [f"Owner: {owner}" if owner else 'Owner: nobody. Make one: sudo ftccad-server owner "NAME"', ""]
    width = max(len(person["name"]) for person in team) + 3
    for person in team:
        if person["laptops"]:
            laptops = ", ".join(laptop["name"] for laptop in person["laptops"])
        elif person["code"]:
            laptops = f"invite waiting, until {moment(_when(person['code']['expires_at'], now), now)}"
        else:
            laptops = "invite ran out" if person["ran_out"] else "no laptop yet"
        ai = "AI on" if person["ai"] else "AI off"
        lines.append(f"  {person['name']:<{width}}{people.CLI_WORDS[person['position']]:<{_POSITION_WIDTH}}"
                     f"{ai:<{_AI_WIDTH}}{laptops}")
    return "\n".join(lines) + "\n\n" + CHANGE_IT


def _changes(store: Store, now: datetime) -> str:
    listed = store.changes()
    if not listed:
        return "No changes yet.\n"
    return "".join(f"{moment(_when(change['at'], now), now)}  {change['text']}\n" for change in listed)


def _invite(store: Store, typed: str, role: str | None, address: str) -> int:
    """A new person and their code, or a code for the next laptop of someone on the team."""
    now = _local_now()
    typed = people.clean_name(typed)   # "Type a name.", or too long
    position = people.position_from_cli(clean_text(role)) if role is not None else None
    person = store.person_named(typed)
    if person is not None:
        name = person["name"]
        if position is not None and position != person["position"]:
            raise ValueError(f"{name} is already {_a(person['position'])}. "
                             f'To change it: sudo ftccad-server role "{name}" {position}')
        new = store.new_laptop_code(person["id"], JETSON, now)
        print(f"{name} is already on the team ({people.CLI_WORDS[person['position']]}).")
        print(f"Code for {name}'s next laptop: {new.code}, until {people.day_time(_when(new.expires_at, now), now)}.")
        return 0
    if position is None:
        raise ValueError(f"{typed} is not on the team yet. Give a position: "
                         f'sudo ftccad-server invite "{typed}" --role builder')
    new = store.invite(typed, position, JETSON, now)
    print(f"Invite for {new.name}, {people.CLI_WORDS[new.position]}. AI: off.")
    print(f"Code: {new.code}")
    print(f"It works once, until {people.day_time(_when(new.expires_at, now), now)}.")
    print(f"In the app: Join with a code. Server address: {address}")
    if (store.person_named(new.name) or {}).get("is_owner"):
        print(f"{new.name} is the owner: the AI runs on their Claude and ChatGPT plans. "
              f'Switch it on with: sudo ftccad-server ai "{new.name}" on')
    return 0


def _ai(store: Store | None, typed: str, on: bool) -> int:
    person = _named(store, typed)
    name = person["name"]
    if person["ai"] == on:
        print(f"The AI is already {'on' if on else 'off'} for {name}.")
        return 0
    if on and not person["is_owner"]:   # the owner's own plans: no question
        owner = _owner_name(store, _local_now())
        plans = f"{owner}'s" if owner else "the owner's"
        print(f"The AI runs on {plans} Claude and ChatGPT plans. Their rules may not allow other people's requests "
              f"(main design, section 3). Switch it on for {name}? [y/N] ", end="", flush=True)
        answer = sys.stdin.readline()
        if not answer:   # no line at all (Ctrl+D): the answer's own line is missing
            print()
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 0
    store.set_ai(person["id"], on, JETSON)
    print(f"The AI is now {'on' if on else 'off'} for {name}.")
    return 0


def _remove_person(store: Store | None, typed: str) -> int:
    person = _named(store, typed)
    now = _local_now()
    mine = next(p for p in store.team(now) if p["id"] == person["id"])
    store.remove_person(person["id"], JETSON)
    count = len(mine["laptops"])
    then = (f" Their {count} laptops no longer work." if count > 1 else " Their laptop no longer works." if count
            else " Their invite no longer works." if mine["code"] else "")
    print(f"Removed {person['name']} from the team.{then}")
    return 0


def _team_command(args: argparse.Namespace, db_path: Path, env: Mapping[str, str]) -> int:
    """invite, people, role, ai, rename, remove-person, remove-laptop and owner, on the database directly:
    they work with the server stopped. Errors change nothing."""
    if args.command in ("invite", "people"):
        store = _open(db_path)
    else:   # no database yet means nobody on the team; do not create the folder just to say so
        store = _open(db_path) if db_path.exists() else None
    if args.command == "invite":
        return _invite(store, args.name, args.role, env.get("FTCCAD_PUBLIC_HOST") or NO_ADDRESS)
    if args.command == "people":
        now = _local_now()
        print(_changes(store, now) if args.changes else people_table(store, now), end="")
        return 0
    if args.command == "remove-laptop":
        name = people.clean_label(args.name)   # as laptop names are kept; Linux allows arguments that can't be printed
        if store is not None and store.remove_laptop(name):
            print(f"Removed {name}. Its key no longer works.")
            return 0
        print(f"No laptop named {name} is active.", file=sys.stderr)
        return 1
    if args.command == "ai":
        return _ai(store, args.name, args.switch == "on")
    if args.command == "remove-person":
        return _remove_person(store, args.name)
    person = _named(store, args.name)
    if args.command == "role":
        position = people.position_from_cli(clean_text(args.position))
        store.set_position(person["id"], position, JETSON)
        print(f"{person['name']} has no position now." if position == "none"
              else f"{person['name']} is now {_a(position)}.")
    elif args.command == "rename":
        new_name = people.clean_name(args.new_name)
        store.rename(person["id"], new_name, JETSON)
        print(f"{person['name']} is now called {new_name}" + ("" if new_name.endswith(".") else "."))
    else:   # owner
        store.set_owner(person["id"])
        print(f"{person['name']} is now the owner.")
    return 0


TEAM_COMMANDS = ("invite", "people", "role", "ai", "rename", "remove-person", "remove-laptop", "owner")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ftccad-server")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="run the server until it is stopped")
    invite = sub.add_parser("invite", help="make a code for a new person, or for the next laptop of someone on "
                                           "the team; prints it once")
    invite.add_argument("name")
    invite.add_argument("--role", metavar="POSITION", help="mentor, lead, builder (needed for a new person)")
    sub.add_parser("people", help="who is on the team").add_argument(
        "--changes", action="store_true", help="who changed what, newest first")
    role = sub.add_parser("role", help="change someone's position")
    role.add_argument("name")
    role.add_argument("position", metavar="POSITION", help="mentor, lead, builder or none")
    ai = sub.add_parser("ai", help="switch the AI on or off for someone")
    ai.add_argument("name")
    ai.add_argument("switch", choices=("on", "off"))
    rename = sub.add_parser("rename", help="change someone's name")
    rename.add_argument("name")
    rename.add_argument("new_name", metavar="NEW_NAME")
    sub.add_parser("remove-person", help="take someone off the team; all their laptops stop working").add_argument(
        "name")
    sub.add_parser("remove-laptop", help="stop a laptop's key from working").add_argument("name", metavar="LAPTOP")
    sub.add_parser("owner", help="make someone the owner (the AI runs on their plans)").add_argument("name")
    sub.add_parser("add-laptop", help="replaced by invite").add_argument("name", nargs="?")
    doctor = sub.add_parser("doctor", help="check that the installed server is ready; exit code 0 if it is")
    runs = doctor.add_mutually_exclusive_group()
    runs.add_argument("--live", action="store_true",
                      help="also send one small request to each AI program (about 7 minutes; uses the plans a "
                           "little; needs the server stopped)")
    runs.add_argument("--trial", action="store_true",
                      help="also run the first tests of helpers in a run (about 10 minutes; uses the plans a "
                           "little; needs the server stopped)")
    doctor.add_argument("--only", choices=CLIS, help="check this program and not the other one")
    doctor.add_argument("--try", dest="tries", metavar="MODEL", action="append", default=[],
                        help="also send one tiny request on this model of the list, such as opus (needs the server "
                             "stopped); may be given more than once")
    sub.add_parser("update-models", help="on the Jetson, with sudo: look for new AI models now, as it does by itself "
                                         "every night; --check only says what it would do")
    limit = sub.add_parser("limit", help="show how much of each plan's limits FTC CAD may use, or change it")
    limit.add_argument("words", nargs="*", metavar="[PLAN] [PERCENT]",
                       help="PERCENT alone sets both plans; PLAN (claude or gpt) and PERCENT sets one")
    sub.add_parser("backup", help="save a checked copy of the database (the last 14 are kept) and copy the new "
                                  "STEP files")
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
            from .vendor_web import network
            run_server(settings, {"claude": ClaudeAdapter(), "codex": CodexAdapter(settings.mcp_port)}, sudo_launcher(),
                       vendors=network())
            return 0
        if args.command == "doctor":
            from . import doctor
            _set_up_logging()
            if args.trial:
                return doctor.main(env, live=False, trial=True)
            return doctor.main(env, live=args.live, only=args.only, tries=tuple(args.tries))
        if args.command == "update-models":   # the Jetson's ftccad-server command never gets here with it
            print("Run it on the Jetson with sudo: sudo ftccad-server update-models", file=sys.stderr)
            return 1
        if args.command == "add-laptop":   # opens nothing
            print(ADD_LAPTOP_MOVED, file=sys.stderr)
            return 1
        db_path = data_dir_from_env(env) / DB_NAME
        if args.command == "backup":
            if not db_path.exists():   # do not make one just to copy it
                print("No database yet: nothing to back up.")
                return 0
            folder = backup_dir_from_env(env)
            print(f"Saved {backup_database(db_path, folder, datetime.now(UTC))}.")
            try:
                copied = backup_files(files_dir_of(db_path.parent), folder / "files")
            except OSError as error:
                print(f"The database was saved, but the STEP files could not be copied: {error}", file=sys.stderr)
                return 1
            try:
                backup_parts(parts_dir_of(db_path.parent) / PARTS_DB_NAME, folder)
            except (OSError, sqlite3.Error) as error:
                print(f"The database and the STEP files were saved, but the part library's list could not be copied: "
                      f"{error}", file=sys.stderr)
                return 1
            if copied:
                print(f"Copied {copied} new file{'' if copied == 1 else 's'} to {folder / 'files'}.")
            return 0
        if args.command == "limit":
            return _limit(_open(db_path), args.words)
        return _team_command(args, db_path, env)
    except (ConfigError, NameInUse, LayoutNotKnown, TeamRefused, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"Could not open the server data: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
