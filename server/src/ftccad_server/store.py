"""Projects, versions, jobs, people and their laptop keys, and FTC CAD's share of each plan, in one
SQLite file.

SQLite can't store half an emoji, and one would lose everything that is saved with it. So all text
from outside goes through `clean_text` here, whoever calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path
from typing import Literal

from . import people
from .protocol import clean_text
from .robots import EMPTY_ROBOT

BUSY_TIMEOUT_S = 30
BACKUPS_KEPT = 14

# The layout of the tables, kept in the file as `PRAGMA user_version`. From v0.1.0 on every change
# of the layout gets a new number and an upgrade step in UPGRADES, or an update would break the
# saved projects. A file made before layouts were numbered says 0.
LAYOUT = 3

CLIS = ("claude", "codex")   # the plans FTC CAD uses

# Layout 1. Never changed: a new layout adds a step below.
SCHEMA = """
CREATE TABLE IF NOT EXISTS laptops (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    removed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS laptops_active_name ON laptops(name) WHERE removed_at IS NULL;
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('subsystem', 'robot')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS versions (
    project_id TEXT NOT NULL REFERENCES projects(id),
    n INTEGER NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL,
    laptop_id TEXT REFERENCES laptops(id),
    job_id TEXT,
    PRIMARY KEY (project_id, n)
);
CREATE TRIGGER IF NOT EXISTS versions_no_update BEFORE UPDATE ON versions
BEGIN SELECT RAISE(ABORT, 'a kept version is never changed'); END;
CREATE TRIGGER IF NOT EXISTS versions_no_replace BEFORE INSERT ON versions
WHEN EXISTS (SELECT 1 FROM versions WHERE project_id = NEW.project_id AND n = NEW.n)
BEGIN SELECT RAISE(ABORT, 'a kept version is never replaced'); END;
CREATE TRIGGER IF NOT EXISTS versions_no_delete BEFORE DELETE ON versions
BEGIN SELECT RAISE(ABORT, 'a kept version is never deleted'); END;
CREATE TABLE IF NOT EXISTS drafts (
    job_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    project_id TEXT NOT NULL REFERENCES projects(id),
    model TEXT NOT NULL,
    session_id TEXT NOT NULL,
    PRIMARY KEY (project_id, model)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    laptop_id TEXT NOT NULL REFERENCES laptops(id),
    state TEXT NOT NULL,
    reason TEXT,
    text TEXT NOT NULL DEFAULT '',
    proposal TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


def _statements(script: str):
    """One statement at a time, so that they run inside the caller's transaction (executescript
    would commit first)."""
    part = ""
    for line in script.splitlines(keepends=True):
        part += line
        if sqlite3.complete_statement(part):
            if part.strip():
                yield part
            part = ""


# Layout 2 adds FTC CAD's share of each plan, and its counts: a ShareBook's saved() as JSON. IF NOT
# EXISTS as in layout 1: a file can be brought back to an older number with its tables kept.
LAYOUT_2 = """
CREATE TABLE IF NOT EXISTS shares (
    cli TEXT PRIMARY KEY CHECK (cli IN ('claude','codex')),
    percent INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 100)
);
CREATE TABLE IF NOT EXISTS share_books (
    cli TEXT PRIMARY KEY,
    book TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# Layout 3 adds people, each laptop's person, the codes that invite people and add laptops, the wrong
# codes per client address, and the team's change list, which is never changed or deleted.
LAYOUT_3 = """
CREATE TABLE IF NOT EXISTS people (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    position TEXT NOT NULL CHECK (position IN ('none','builder','lead','mentor')),
    ai INTEGER NOT NULL DEFAULT 0 CHECK (ai IN (0,1)),
    is_owner INTEGER NOT NULL DEFAULT 0 CHECK (is_owner IN (0,1)),
    created_at TEXT NOT NULL,
    removed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS people_active_name ON people(name_key) WHERE removed_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS people_one_owner ON people(is_owner) WHERE is_owner = 1 AND removed_at IS NULL;
CREATE TABLE IF NOT EXISTS codes (
    hash TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people(id),
    for_new_person INTEGER NOT NULL CHECK (for_new_person IN (0,1)),
    made_by_laptop TEXT REFERENCES laptops(id),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    cancelled_at TEXT,
    used_at TEXT,
    used_key_hash TEXT,
    laptop_id TEXT REFERENCES laptops(id)
);
CREATE TABLE IF NOT EXISTS wrong_codes (
    address TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS wrong_codes_by_address ON wrong_codes(address, at);
CREATE TABLE IF NOT EXISTS team_changes (
    n INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    by_person TEXT REFERENCES people(id),
    on_jetson INTEGER NOT NULL CHECK (on_jetson IN (0,1)),
    kind TEXT NOT NULL CHECK (kind IN ('update','invite','code','join','position','rename','ai','remove_person',
                                       'remove_laptop','cancel','owner')),
    person_id TEXT REFERENCES people(id),
    detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TRIGGER IF NOT EXISTS team_changes_no_update BEFORE UPDATE ON team_changes
BEGIN SELECT RAISE(ABORT, 'a team change is never changed'); END;
CREATE TRIGGER IF NOT EXISTS team_changes_no_delete BEFORE DELETE ON team_changes
BEGIN SELECT RAISE(ABORT, 'a team change is never deleted'); END;
"""

# Columns layout 3 adds to laptops. ALTER TABLE has no IF NOT EXISTS, so each is added only when missing.
LAYOUT_3_LAPTOP_COLUMNS = (("person_id", "TEXT REFERENCES people(id)"), ("seen_at", "TEXT"))

UPGRADE_3_NOTE = ('Every laptop from before is now Vlad\'s (the owner, a mentor, AI on). '
                  'To change the name: sudo ftccad-server rename "Vlad" "..."')


def _owner(db: sqlite3.Connection) -> str:
    """The Jetson's owner. Before there is one: "Vlad", a mentor with the AI on, as the update to
    layout 3 makes them (today only Vlad has keys), with the team change that says so."""
    row = db.execute("SELECT id FROM people WHERE is_owner = 1 AND removed_at IS NULL").fetchone()
    if row:
        return row[0]
    person, now = str(uuid.uuid4()), _now()
    db.execute("INSERT INTO people (id, name, name_key, position, ai, is_owner, created_at) "
               "VALUES (?, 'Vlad', 'vlad', 'mentor', 1, 1, ?)", (person, now))
    db.execute("INSERT INTO team_changes (at, on_jetson, kind, person_id) VALUES (?, 1, 'update', ?)", (now, person))
    return person


def _first_owner(db: sqlite3.Connection) -> str:
    """add-laptop's owner. On a new Jetson, with nobody on the team: "Vlad", a mentor, with the AI off (a
    new Jetson's first owner starts with it off; Vlad switches it on with one command), made the owner on
    the Jetson. Not the update's team change: nothing was updated."""
    row = db.execute("SELECT id FROM people WHERE is_owner = 1 AND removed_at IS NULL").fetchone()
    if row:
        return row[0]
    person, now = str(uuid.uuid4()), _now()
    db.execute("INSERT INTO people (id, name, name_key, position, ai, is_owner, created_at) "
               "VALUES (?, 'Vlad', 'vlad', 'mentor', 0, 1, ?)", (person, now))
    db.execute("INSERT INTO team_changes (at, on_jetson, kind, person_id) VALUES (?, 1, 'owner', ?)", (now, person))
    return person


def _layout_0_to_1(db: sqlite3.Connection) -> None:
    for statement in _statements(SCHEMA):   # adds what a file from before numbered layouts lacks, keeps the rest
        db.execute(statement)


def _layout_1_to_2(db: sqlite3.Connection) -> None:
    for statement in _statements(LAYOUT_2):
        db.execute(statement)


def _layout_2_to_3(db: sqlite3.Connection) -> bool:
    """True when there were laptops: every one of them is now the owner's, Vlad's, removed ones too
    (History names their person)."""
    for statement in _statements(LAYOUT_3):
        db.execute(statement)
    have = {row[1] for row in db.execute("PRAGMA table_info(laptops)")}
    for column, kind in LAYOUT_3_LAPTOP_COLUMNS:
        if column not in have:
            db.execute(f"ALTER TABLE laptops ADD COLUMN {column} {kind}")
    if db.execute("SELECT 1 FROM laptops WHERE person_id IS NULL LIMIT 1").fetchone() is None:
        return False   # no laptops: nobody is made
    db.execute("UPDATE laptops SET person_id = ? WHERE person_id IS NULL", (_owner(db),))
    return True


# Each step takes a file from the layout number to the next one. It runs inside a transaction that also
# sets the new number, so it must not commit (no executescript), and it is never run twice. What it
# returns, `_upgrade` gives back under the layout it started from.
UPGRADES = {0: _layout_0_to_1, 1: _layout_1_to_2, 2: _layout_2_to_3}


class LayoutNotKnown(Exception):
    """The file has a layout this server does not know. The message is meant to be shown as it is."""


class NotFound(Exception):
    """No such project or version."""


class NameInUse(Exception):
    """A laptop with this name is already active."""


class Busy(sqlite3.OperationalError):
    """Another program held the database for too long. Trying again later can work."""


JETSON = None   # `by` for the Jetson's own commands: they may do everything


@dataclass(frozen=True)
class Caller:
    """A laptop that talks to the server, and its person, as they are in the database now."""
    laptop_id: str
    laptop_name: str
    person_id: str
    name: str
    position: str
    ai: bool
    is_owner: bool


@dataclass(frozen=True)
class NewCode:
    code: str          # shown once, "XXXX-XXXX-XXXX"; the database keeps only its hash
    person_id: str
    name: str
    position: str
    expires_at: str    # UTC ISO 8601


TeamProblem = Literal["name", "position", "rights", "owner", "mentor", "full", "invites", "wrong", "used",
                      "ran_out", "cancelled", "too_many", "not_found", "key"]


class TeamRefused(Exception):
    """A change of the team, or a join, that the rules refuse. str() is the sentence, shown as it is."""

    def __init__(self, problem: TeamProblem, sentence: str, at: str | None = None):
        super().__init__(sentence)
        self.problem = problem
        self.at = at   # UTC ISO: when a code ran out, or until when an address waits


class _WrongCode(Exception):
    """A typed code that is not a code, or that matches none. Counted for its address, outside the change."""


class VersionConflict(Exception):
    def __init__(self, latest: int):
        super().__init__(f"The project is already at version {latest}.")
        self.latest = latest


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


KEY_HASH = re.compile(r"[0-9a-f]{64}")
OWNER_ON_JETSON = "The owner is changed on the Jetson."
NOBODY = "Nobody like that is on the team."
REMOVED_LAPTOP = "This laptop was removed from the team. Ask a mentor for a new code."
WRONG_CODE = "This code isn't right. Check it, or ask a mentor for a new one."
BAD_KEY = "This laptop's key can't be used. Try again."
OWN_NAME = "Ask a mentor or the Jetson to change your name."
SEEN_EVERY = timedelta(minutes=1)

_CALLER = ("SELECT l.id, l.name, p.id, p.name, p.position, p.ai, p.is_owner FROM laptops l "
           "JOIN people p ON p.id = l.person_id WHERE l.removed_at IS NULL AND p.removed_at IS NULL AND ")
_PERSON = "id, name, position, ai, is_owner"
# A code is alive (waiting) when unused, not cancelled, not run out, its person is on the team and the
# laptop that made it was not removed.
_CODES = "FROM codes c JOIN people p ON p.id = c.person_id LEFT JOIN laptops m ON m.id = c.made_by_laptop"
_ALIVE = ("c.used_at IS NULL AND c.cancelled_at IS NULL AND c.expires_at > ? AND p.removed_at IS NULL "
          "AND m.removed_at IS NULL")


def _caller(row: tuple | None) -> Caller | None:
    if row is None:
        return None
    laptop_id, laptop_name, person_id, name, position, ai, is_owner = row
    return Caller(laptop_id, laptop_name, person_id, name, position, bool(ai), bool(is_owner))


def _person_dict(row: tuple) -> dict:
    person_id, name, position, ai, is_owner = row
    return {"id": person_id, "name": name, "position": position, "ai": bool(ai), "is_owner": bool(is_owner)}


def _record(db: sqlite3.Connection, at: str, by_person: str | None, kind: str, person_id: str | None,
            detail: dict | None = None) -> None:
    """One row of the team's change list. by_person None: the Jetson."""
    db.execute("INSERT INTO team_changes (at, by_person, on_jetson, kind, person_id, detail) VALUES (?,?,?,?,?,?)",
               (at, by_person, int(by_person is None), kind, person_id, json.dumps(detail or {})))


_JOB = "id, project_id, laptop_id, state, reason"
_FINISHED = "state IN ('done','failed','stopped')"


def _need_cli(cli: str) -> None:
    if cli not in CLIS:
        raise ValueError(f"There is no plan called {cli!r}; the plans are {' and '.join(CLIS)}.")


def _job(row: tuple) -> dict:
    return dict(zip(_JOB.split(", "), row))


def _layout(db: sqlite3.Connection) -> int:
    return db.execute("PRAGMA user_version").fetchone()[0]


def _refuse_unknown(path: Path, layout: int) -> None:
    if layout > LAYOUT:
        raise LayoutNotKnown(
            f"The database {path} was made by a newer FTC CAD server (layout {layout}; this server knows "
            f"layout {LAYOUT}). Update the server; the database was not changed.")
    if layout < 0:
        raise LayoutNotKnown(f"The database {path} has a layout that is not known ({layout}). It was not changed.")


def read_layout(path: Path) -> int | None:
    """The layout number of the file, None if there is no file. Changes nothing."""
    if not Path(path).exists():
        return None
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_S)
    try:
        return _layout(db)
    finally:
        db.close()


def _upgrade(path: Path, db: sqlite3.Connection) -> dict[int, object]:
    """Brings an older layout up to LAYOUT, one step at a time, each step and its number in one
    transaction. A copy of the file is kept first, beside it, named after the first step's layout.
    Gives back what each step that ran here returned, by the layout it started from."""
    done: dict[int, object] = {}
    layout = _layout(db)
    if layout < LAYOUT and db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]:
        _checked_copy(path, _free_name(path.parent, f"ftccad-before-layout-{layout + 1}-{_stamp()}"))
    while True:
        db.execute("BEGIN IMMEDIATE")
        try:
            layout = _layout(db)   # again, now that no one else can change it
            _refuse_unknown(path, layout)
            if layout >= LAYOUT:
                db.execute("COMMIT")
                return done
            result = UPGRADES[layout](db)
            db.execute(f"PRAGMA user_version = {layout + 1}")
            db.execute("COMMIT")
            done[layout] = result
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _free_name(folder: Path, stem: str) -> Path:
    target, n = folder / f"{stem}.db", 1
    while target.exists():
        n += 1
        target = folder / f"{stem}-{n}.db"
    return target


def _checked_copy(path: Path, target: Path) -> None:
    """A whole copy (VACUUM INTO: a plain copy of the open file can miss what is still in its log),
    checked, mode 0600. Under its own name only when it is complete."""
    part = target.with_name(f".{target.name}.part")
    part.unlink(missing_ok=True)
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_S)
        try:
            db.execute("VACUUM INTO ?", (str(part),))
        finally:
            db.close()
        part.chmod(0o600)
        check = sqlite3.connect(f"file:{part}?mode=ro", uri=True)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("the copy of the database is damaged")
        finally:
            check.close()
        part.rename(target)
    finally:
        part.unlink(missing_ok=True)


def backup_database(path: Path, folder: Path, now: datetime, keep: int = BACKUPS_KEPT) -> Path:
    """A checked copy of the database in `folder`, named after `now` (UTC); only the newest `keep` stay.
    It never changes the database: a file in another layout is refused, also an older one, which the
    server upgrades when it starts."""
    path, folder = Path(path), Path(folder)
    layout = read_layout(path)
    if layout is None:
        raise FileNotFoundError(f"There is no database at {path}.")
    _refuse_unknown(path, layout)
    if layout != LAYOUT:
        raise LayoutNotKnown(
            f"The database {path} has layout {layout}; this server keeps layout {LAYOUT}. Start the server "
            "once: it upgrades the database, after keeping a copy of it. Then back it up.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    target = _free_name(folder, f"ftccad-{_stamp(now)}")
    _checked_copy(path, target)
    for old in sorted(folder.glob("ftccad-*.db"), key=lambda p: p.stat().st_mtime_ns)[:-keep]:
        old.unlink()
    return target


class Store:
    """Safe to use from several threads: every call opens its own connection."""

    def __init__(self, path: Path, busy_timeout_s: float = BUSY_TIMEOUT_S):
        self.path = Path(path)
        # To be shown to whoever started the server: set when this Store took a file with laptops to layout 3.
        self.upgrade_note: str | None = None
        self.busy_timeout_s = busy_timeout_s   # for every call after this one
        folder = self.path.parent
        folder.mkdir(parents=True, exist_ok=True)
        if folder.stat().st_mode & 0o077:  # the folder is ours alone
            try:
                folder.chmod(0o700)
            except OSError:
                raise OSError(
                    f"The data folder {folder} can be used by other users and could not be closed."
                ) from None
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        db = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        try:
            _refuse_unknown(self.path, _layout(db))   # before anything is written to it
            db.execute("PRAGMA journal_mode=WAL").fetchone()  # kept in the file from now on
            if _upgrade(self.path, db).get(2):
                self.upgrade_note = UPGRADE_3_NOTE
        finally:
            db.close()

    @contextmanager
    def _tx(self, write: bool = True):
        db = sqlite3.connect(self.path, timeout=self.busy_timeout_s, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_BUSY:   # the rest says which kind of busy
                raise Busy(str(error)) from None
            raise
        finally:
            db.close()

    def backup(self, folder: Path, now: datetime, keep: int = BACKUPS_KEPT) -> Path:
        return backup_database(self.path, folder, now, keep)

    def _need_project(self, db, project_id: str) -> None:
        if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise NotFound("No such project.")

    # laptops and keys

    def add_laptop(self, name: str) -> str:
        """A laptop of the owner (made "Vlad" if there is none yet), until invites replace this."""
        name = people.clean_label(name)
        if not name:
            raise ValueError("The laptop needs a name.")
        key = secrets.token_urlsafe(32)
        with self._tx() as db:
            person = _first_owner(db)
            try:
                db.execute(
                    "INSERT INTO laptops (id, name, key_hash, created_at, person_id) VALUES (?,?,?,?,?)",
                    (str(uuid.uuid4()), name, _hash(key), _now(), person),
                )
            except sqlite3.IntegrityError:
                raise NameInUse(f"A laptop named {name!r} already exists.") from None
        return key

    def caller_for_key(self, key: str) -> Caller | None:
        """None also when the laptop or its person was removed."""
        with self._tx(write=False) as db:
            return _caller(db.execute(_CALLER + "l.key_hash=?", (_hash(key),)).fetchone())

    def key_was_removed(self, key: str) -> bool:
        """The key's laptop exists and was removed (or its person was)."""
        with self._tx(write=False) as db:
            row = db.execute(
                "SELECT 1 FROM laptops l LEFT JOIN people p ON p.id = l.person_id WHERE l.key_hash=? "
                "AND (l.removed_at IS NOT NULL OR p.removed_at IS NOT NULL)", (_hash(key),)).fetchone()
        return row is not None

    def caller(self, laptop_id: str) -> Caller | None:
        with self._tx(write=False) as db:
            return _caller(db.execute(_CALLER + "l.id=?", (laptop_id,)).fetchone())

    def laptop_for_key(self, key: str) -> str | None:
        caller = self.caller_for_key(key)
        return caller.laptop_id if caller else None

    def has_laptop(self, laptop_id: str) -> bool:
        """False also after it, or its person, was removed."""
        return self.caller(laptop_id) is not None

    def seen(self, laptop_id: str, now: datetime) -> None:
        """Written at most once a minute per laptop (and again if the clock went back), so that every
        request doesn't take the write lock."""
        at, stale = _iso(now), _iso(now - SEEN_EVERY)
        when = "id=? AND removed_at IS NULL AND (seen_at IS NULL OR seen_at <= ? OR seen_at > ?)"
        with self._tx(write=False) as db:
            if db.execute(f"SELECT 1 FROM laptops WHERE {when}", (laptop_id, stale, at)).fetchone() is None:
                return
        with self._tx() as db:
            db.execute(f"UPDATE laptops SET seen_at=? WHERE {when}", (at, laptop_id, stale, at))

    # the team: every rule is checked inside the one write transaction of the change

    def _actor(self, db, by: Caller | None) -> Caller | None:
        """Who asks, as they are now (never as the app last saw them). None: the Jetson."""
        if by is JETSON:
            return None
        actor = _caller(db.execute(_CALLER + "l.id=?", (by.laptop_id,)).fetchone())
        if actor is None:
            raise TeamRefused("rights", REMOVED_LAPTOP)
        return actor

    @staticmethod
    def _need_mentor(actor: Caller | None) -> None:
        if actor is not None and not people.may(actor.position, "run_team"):
            raise TeamRefused("rights", people.refusal(actor.position, "run_team"))

    @staticmethod
    def _not_owner(actor: Caller | None, target: dict) -> None:
        if actor is not None and target["is_owner"]:
            raise TeamRefused("owner", OWNER_ON_JETSON)

    @staticmethod
    def _person(db, person_id: str) -> dict:
        row = db.execute(f"SELECT {_PERSON} FROM people WHERE id=? AND removed_at IS NULL", (person_id,)).fetchone()
        if row is None:
            raise TeamRefused("not_found", NOBODY)
        return _person_dict(row)

    @staticmethod
    def _keep_a_mentor(db, actor: Caller | None) -> None:
        """In the app, a change that leaves no mentor is refused. The Jetson may."""
        if actor is not None and db.execute(
                "SELECT 1 FROM people WHERE position='mentor' AND removed_at IS NULL LIMIT 1").fetchone() is None:
            raise TeamRefused("mentor", "The team needs at least one mentor.")

    @staticmethod
    def _position(word: str) -> str:
        if word not in people.POSITIONS:
            raise TeamRefused("position", f"There is no position called {clean_text(str(word))}.")
        return word

    @staticmethod
    def _free_name(db, typed: str, person_id: str | None = None) -> str:
        """The cleaned name, if nobody else on the team has it (ignoring capitals)."""
        try:
            name = people.clean_name(typed)
        except ValueError as error:
            raise TeamRefused("name", str(error)) from None
        if db.execute("SELECT 1 FROM people WHERE name_key=? AND removed_at IS NULL AND id IS NOT ?",
                      (people.name_key(name), person_id)).fetchone():
            raise TeamRefused("name", f"There is already a {name} on the team. Add a last name or an initial.")
        return name

    @staticmethod
    def _make_code(db, actor: Caller | None, person: dict, for_new_person: bool, now: datetime) -> NewCode:
        """A new code replaces the person's older waiting one. An invite (for someone who never had a
        laptop) counts against the waiting invites."""
        db.execute("UPDATE codes SET cancelled_at=? WHERE person_id=? AND used_at IS NULL AND cancelled_at IS NULL",
                   (_iso(now), person["id"]))
        if for_new_person and db.execute(
                f"SELECT count(*) {_CODES} WHERE c.for_new_person=1 AND {_ALIVE}", (_iso(now),)
        ).fetchone()[0] >= people.MAX_WAITING_INVITES:
            raise TeamRefused("invites", f"There are {people.MAX_WAITING_INVITES} invites waiting, the most. "
                                         "Cancel one first.")
        code, expires_at = people.new_code(), _iso(now + people.CODE_LIFE)
        db.execute("INSERT INTO codes (hash, person_id, for_new_person, made_by_laptop, created_at, expires_at) "
                   "VALUES (?,?,?,?,?,?)",
                   (people.code_hash(people.normalize_code(code)), person["id"], int(for_new_person),
                    actor.laptop_id if actor else None, _iso(now), expires_at))
        return NewCode(code, person["id"], person["name"], person["position"], expires_at)

    def invite(self, name: str, position: str, by: Caller | None, now: datetime) -> NewCode:
        """A new person, with the AI off, and their first code. The first mentor invited on the Jetson
        when there is no owner becomes the owner."""
        with self._tx() as db:
            actor = self._actor(db, by)
            self._need_mentor(actor)
            if self._position(position) == "none":
                raise TeamRefused("position", "Invite someone as a Builder, a Mechanical lead or a Mentor.")
            name = self._free_name(db, name)
            owner = actor is None and position == "mentor" and db.execute(
                "SELECT 1 FROM people WHERE is_owner=1 AND removed_at IS NULL").fetchone() is None
            person = {"id": str(uuid.uuid4()), "name": name, "position": position, "ai": False, "is_owner": owner}
            db.execute("INSERT INTO people (id, name, name_key, position, ai, is_owner, created_at) "
                       "VALUES (?,?,?,?,0,?,?)", (person["id"], name, people.name_key(name), position, int(owner),
                                                  _iso(now)))
            by_person = actor.person_id if actor else None
            _record(db, _iso(now), by_person, "invite", person["id"], {"position": position})
            if owner:
                _record(db, _iso(now), by_person, "owner", person["id"])
            return self._make_code(db, actor, person, True, now)

    def new_laptop_code(self, person_id: str, by: Caller | None, now: datetime) -> NewCode:
        """Anyone may make a code for their own next laptop. For someone else: a mentor, but not for
        the owner, and not for someone whose AI is on (only they or the Jetson)."""
        with self._tx() as db:
            actor = self._actor(db, by)
            own = actor is not None and actor.person_id == person_id
            if not own:
                self._need_mentor(actor)
            person = self._person(db, person_id)
            if not own:
                self._not_owner(actor, person)
                if actor is not None and person["ai"]:
                    raise TeamRefused("rights", f"Only {person['name']} or the Jetson can make a code for another "
                                                f"laptop of {person['name']}.")
            had_a_laptop = db.execute("SELECT 1 FROM laptops WHERE person_id=? LIMIT 1", (person_id,)).fetchone()
            new = self._make_code(db, actor, person, had_a_laptop is None, now)
            if had_a_laptop:
                _record(db, _iso(now), actor.person_id if actor else None, "code", person_id)
            else:   # a new invite for someone who never joined, as the first one
                _record(db, _iso(now), actor.person_id if actor else None, "invite", person_id,
                        {"position": person["position"]})
            return new

    def cancel_code(self, person_id: str, by: Caller | None, now: datetime | None = None) -> None:
        """A mentor cancels anyone's waiting code but the owner's; a person their own. Only a live code:
        one that ran out stays "ran out". `now` for tests; the clock otherwise."""
        with self._tx() as db:
            actor = self._actor(db, by)
            own = actor is not None and actor.person_id == person_id
            if not own:
                self._need_mentor(actor)
            person = self._person(db, person_id)
            if not own:
                self._not_owner(actor, person)
            at = _iso(now or datetime.now(timezone.utc))
            cancelled = db.execute(f"UPDATE codes SET cancelled_at=? WHERE hash IN (SELECT c.hash {_CODES} "
                                   f"WHERE c.person_id=? AND {_ALIVE})", (at, person_id, at)).rowcount
            if cancelled:
                _record(db, at, actor.person_id if actor else None, "cancel", person_id)

    @staticmethod
    def _cancel_codes_by_others(db, person_id: str, at: str) -> None:
        """Once a person's AI is on, or they are the owner, a code for them that someone else's laptop
        made is no good: only they or the Jetson make codes for them now. (join checks it again.)"""
        db.execute("UPDATE codes SET cancelled_at=? WHERE person_id=? AND used_at IS NULL AND cancelled_at IS NULL "
                   "AND made_by_laptop IN (SELECT id FROM laptops WHERE person_id IS NOT ?)",
                   (at, person_id, person_id))

    def set_position(self, person_id: str, position: str, by: Caller | None) -> None:
        with self._tx() as db:
            actor = self._actor(db, by)
            self._need_mentor(actor)
            self._position(position)
            person = self._person(db, person_id)
            self._not_owner(actor, person)
            if person["position"] == position:
                return
            db.execute("UPDATE people SET position=? WHERE id=?", (position, person_id))
            self._keep_a_mentor(db, actor)
            _record(db, _now(), actor.person_id if actor else None, "position", person_id, {"position": position})

    def rename(self, person_id: str, name: str, by: Caller | None) -> None:
        with self._tx() as db:
            actor = self._actor(db, by)
            self._need_mentor(actor)
            person = self._person(db, person_id)
            self._not_owner(actor, person)
            if actor is not None and actor.person_id == person_id:   # nobody renames themselves in the app
                raise TeamRefused("rights", OWN_NAME)
            name = self._free_name(db, name, person_id)
            if name == person["name"]:
                return
            db.execute("UPDATE people SET name=?, name_key=? WHERE id=?", (name, people.name_key(name), person_id))
            _record(db, _now(), actor.person_id if actor else None, "rename", person_id, {"from": person["name"]})

    def set_ai(self, person_id: str, on: bool, by: Caller | None) -> None:
        """The app can only switch the AI off, and never the owner's. Only the Jetson switches it on."""
        on = bool(on)
        with self._tx() as db:
            actor = self._actor(db, by)
            self._need_mentor(actor)
            person = self._person(db, person_id)
            self._not_owner(actor, person)
            if on and actor is not None:
                raise TeamRefused("rights", "Only Vlad can switch the AI on, on the Jetson.")
            if person["ai"] == on:
                return
            now = _now()
            db.execute("UPDATE people SET ai=? WHERE id=?", (int(on), person_id))
            if on:
                self._cancel_codes_by_others(db, person_id, now)
            _record(db, now, actor.person_id if actor else None, "ai", person_id, {"on": on})

    def remove_person(self, person_id: str, by: Caller | None) -> None:
        """The person and all their laptops; their codes die with them."""
        with self._tx() as db:
            actor = self._actor(db, by)
            self._need_mentor(actor)
            person = self._person(db, person_id)
            self._not_owner(actor, person)
            now = _now()
            db.execute("UPDATE people SET removed_at=? WHERE id=?", (now, person_id))
            db.execute("UPDATE laptops SET removed_at=? WHERE person_id=? AND removed_at IS NULL", (now, person_id))
            self._keep_a_mentor(db, actor)
            _record(db, now, actor.person_id if actor else None, "remove_person", person_id)

    def remove_laptop_by_id(self, laptop_id: str, by: Caller | None) -> None:
        """A mentor removes any laptop but the owner's; a person their own. The codes it made die."""
        with self._tx() as db:
            actor = self._actor(db, by)
            laptop = _caller(db.execute(_CALLER + "l.id=?", (laptop_id,)).fetchone())
            if laptop is None:
                raise TeamRefused("not_found", NOBODY)
            if actor is None or actor.person_id != laptop.person_id:
                self._need_mentor(actor)
            self._not_owner(actor, self._person(db, laptop.person_id))
            now = _now()
            db.execute("UPDATE laptops SET removed_at=? WHERE id=?", (now, laptop_id))
            _record(db, now, actor.person_id if actor else None, "remove_laptop", laptop.person_id,
                    {"laptop": laptop.laptop_name})

    def remove_laptop(self, name: str) -> bool:
        """The Jetson's remove-laptop, by the laptop's name."""
        name = people.clean_label(name)
        with self._tx() as db:
            row = db.execute("SELECT id, person_id FROM laptops WHERE name=? AND removed_at IS NULL", (name,)).fetchone()
            if row is None:
                return False
            now = _now()
            db.execute("UPDATE laptops SET removed_at=? WHERE id=?", (now, row[0]))
            _record(db, now, None, "remove_laptop", row[1], {"laptop": name})
        return True

    def set_owner(self, person_id: str) -> None:
        """The Jetson only: moves the owner mark."""
        with self._tx() as db:
            person = self._person(db, person_id)
            if person["is_owner"]:
                return
            db.execute("UPDATE people SET is_owner=0 WHERE is_owner=1 AND removed_at IS NULL")
            db.execute("UPDATE people SET is_owner=1 WHERE id=?", (person_id,))
            now = _now()
            self._cancel_codes_by_others(db, person_id, now)
            _record(db, now, None, "owner", person_id)

    def person_named(self, name: str) -> dict | None:
        """By name, ignoring capitals; only people on the team."""
        try:
            key = people.name_key(name)
        except ValueError:
            return None
        with self._tx(write=False) as db:
            row = db.execute(f"SELECT {_PERSON} FROM people WHERE name_key=? AND removed_at IS NULL", (key,)).fetchone()
        return _person_dict(row) if row else None

    def team(self, now: datetime) -> list[dict]:
        """Every person on the team, the owner first, then as they came."""
        at = _iso(now)
        with self._tx(write=False) as db:
            team = []
            for row in db.execute(f"SELECT {_PERSON} FROM people WHERE removed_at IS NULL "
                                  "ORDER BY is_owner DESC, created_at, rowid").fetchall():
                person = _person_dict(row)
                person["laptops"] = [
                    {"id": laptop_id, "name": name, "seen_at": seen_at} for laptop_id, name, seen_at in db.execute(
                        "SELECT id, name, seen_at FROM laptops WHERE person_id=? AND removed_at IS NULL "
                        "ORDER BY created_at, rowid", (person["id"],))]
                person["seen_at"] = max((l["seen_at"] for l in person["laptops"] if l["seen_at"]), default=None)
                code = db.execute(f"SELECT c.for_new_person, c.expires_at, c.made_by_laptop {_CODES} "
                                  f"WHERE c.person_id=? AND {_ALIVE} ORDER BY c.created_at DESC, c.rowid DESC LIMIT 1",
                                  (person["id"], at)).fetchone()
                person["code"] = ({"for_new_person": code[0], "expires_at": code[1], "made_by_laptop": code[2]}
                                  if code else None)
                newest = db.execute("SELECT used_at, cancelled_at, expires_at FROM codes WHERE person_id=? "
                                    "ORDER BY created_at DESC, rowid DESC LIMIT 1", (person["id"],)).fetchone()
                person["ran_out"] = (code is None and not person["laptops"] and newest is not None
                                     and newest[0] is None and newest[1] is None and newest[2] <= at)
                team.append(person)
        return team

    def changes(self) -> list[dict]:
        """The team's change list, newest first, with names as they are now. The Jetson's changes name the
        owner of that moment: "Vlad (on the Jetson)"."""
        with self._tx(write=False) as db:
            names = {pid: name + (" (removed)" if removed_at else "")
                     for pid, name, removed_at in db.execute("SELECT id, name, removed_at FROM people")}
            rows = db.execute("SELECT at, by_person, on_jetson, kind, person_id, detail FROM team_changes "
                              "ORDER BY n").fetchall()
        owner, listed = None, []
        for at, by_person, on_jetson, kind, person_id, detail in rows:
            by = (f"{names[owner]} (on the Jetson)" if owner else "The Jetson") if on_jetson else names.get(by_person, "")
            detail = json.loads(detail)
            if "from" in detail:
                detail["old"] = detail["from"]
            listed.append({"at": at, "text": people.change_text(kind, by, names.get(person_id, ""), detail)})
            if kind in ("update", "owner"):
                owner = person_id
        return listed[::-1]

    # joining: the only way in without a key

    @staticmethod
    def _wait(db, address: str, now: datetime) -> None:
        tries = db.execute("SELECT at FROM wrong_codes WHERE address=? AND at > ? ORDER BY at",
                           (address, _iso(now - people.WRONG_WINDOW))).fetchall()
        if len(tries) >= people.WRONG_TRIES:
            until = datetime.fromisoformat(tries[0][0]) + people.WRONG_WINDOW
            raise TeamRefused("too_many", f"Too many wrong codes from this laptop. Try again at "
                                          f"{until.astimezone():%H:%M}.", _iso(until))   # the Jetson's time

    def _wrong(self, address: str, now: datetime) -> TeamRefused:
        with self._tx() as db:   # its own transaction: it counts even though the try is refused
            db.execute("INSERT INTO wrong_codes (address, at) VALUES (?,?)", (address, _iso(now)))
        return TeamRefused("wrong", WRONG_CODE)

    @staticmethod
    def _code(db, typed: str) -> dict:
        normalized = people.normalize_code(typed) if isinstance(typed, str) else None
        if normalized is None:
            raise _WrongCode
        row = db.execute(
            "SELECT c.hash, c.person_id, c.expires_at, c.cancelled_at, c.used_at, c.used_key_hash, c.laptop_id, "
            f"p.name, p.position, p.removed_at, m.removed_at, p.ai, p.is_owner, m.person_id {_CODES} WHERE c.hash=?",
            (people.code_hash(normalized),)).fetchone()
        if row is None:
            raise _WrongCode
        return dict(zip(("hash", "person_id", "expires_at", "cancelled_at", "used_at", "used_key_hash", "laptop_id",
                         "name", "position", "person_removed_at", "maker_removed_at", "ai", "is_owner", "maker"), row))

    @staticmethod
    def _need_usable(code: dict, now: datetime) -> None:
        """A code that matches says why it can't be used. Not a wrong try."""
        if code["used_at"]:
            raise TeamRefused("used", "This code was already used.")
        if code["expires_at"] <= _iso(now):
            expires = datetime.fromisoformat(code["expires_at"])
            raise TeamRefused("ran_out", f"This code ran out on {people.day_time(expires, now.astimezone())}. "
                                         "Ask for a new one.", code["expires_at"])
        if code["cancelled_at"] or code["person_removed_at"] or code["maker_removed_at"] or (
                # the AI was switched on, or they became the owner, after someone else's laptop made it
                (code["ai"] or code["is_owner"]) and code["maker"] is not None and code["maker"] != code["person_id"]):
            raise TeamRefused("cancelled", "This code was cancelled. Ask a mentor for a new one.")

    def check_code(self, typed: str, address: str, now: datetime) -> tuple[str, str]:
        """Whose code it is, and for which position. Uses nothing up."""
        try:
            with self._tx(write=False) as db:
                self._wait(db, address, now)
                code = self._code(db, typed)
                self._need_usable(code, now)
                return code["name"], code["position"]
        except _WrongCode:
            raise self._wrong(address, now) from None

    def join(self, typed: str, laptop_name: str, key_hash: str, old_key: str | None, address: str,
             now: datetime) -> Caller:
        """Ties the laptop's key (its SHA-256) to the code's person, with the position the code was made
        for. The same code with the same key again gets the same answer and changes nothing."""
        try:
            with self._tx() as db:
                self._wait(db, address, now)
                if not isinstance(key_hash, str) or not KEY_HASH.fullmatch(key_hash):
                    raise TeamRefused("key", BAD_KEY)
                code = self._code(db, typed)
                if code["used_at"] and code["used_key_hash"] == key_hash:
                    again = _caller(db.execute(_CALLER + "l.id=?", (code["laptop_id"],)).fetchone())
                    if again is not None:
                        return again
                self._need_usable(code, now)
                if db.execute("SELECT 1 FROM laptops WHERE key_hash=?", (key_hash,)).fetchone():
                    raise TeamRefused("key", BAD_KEY)
                person_id, at = code["person_id"], _iso(now)
                if old_key:   # this laptop's entry from before goes in the same step
                    old = db.execute("SELECT id, name, person_id FROM laptops WHERE key_hash=? AND removed_at IS NULL",
                                     (_hash(old_key),)).fetchone()
                    if old:
                        db.execute("UPDATE laptops SET removed_at=? WHERE id=?", (at, old[0]))
                        _record(db, at, person_id, "remove_laptop", old[2], {"laptop": old[1]})
                active = [name for (name,) in db.execute(
                    "SELECT name FROM laptops WHERE person_id=? AND removed_at IS NULL", (person_id,))]
                if len(active) >= people.MAX_LAPTOPS:
                    raise TeamRefused("full", f"{code['name']} has {people.MAX_LAPTOPS} laptops, the most. "
                                              "Remove one first.")
                taken = {name for (name,) in db.execute("SELECT name FROM laptops WHERE removed_at IS NULL")}
                wanted = people.clean_label(laptop_name if isinstance(laptop_name, str) else "")
                name = people.free_laptop_name(wanted or people.laptop_name_for(code["name"]), taken)
                laptop_id = str(uuid.uuid4())
                db.execute("INSERT INTO laptops (id, name, key_hash, created_at, person_id, seen_at) VALUES (?,?,?,?,?,?)",
                           (laptop_id, name, key_hash, at, person_id, at))
                db.execute("UPDATE codes SET used_at=?, used_key_hash=?, laptop_id=? WHERE hash=?",
                           (at, key_hash, laptop_id, code["hash"]))
                _record(db, at, person_id, "join", person_id, {"laptop": name})
                return _caller(db.execute(_CALLER + "l.id=?", (laptop_id,)).fetchone())
        except _WrongCode:
            raise self._wrong(address, now) from None

    # projects and versions

    def create_project(self, name: str, kind: Literal["subsystem", "robot"]) -> str:
        name = clean_text(name).strip()
        if not name:
            raise ValueError("The project needs a name.")
        if kind not in ("subsystem", "robot"):
            raise ValueError("The kind must be 'subsystem' or 'robot'.")
        project_id = str(uuid.uuid4())
        if kind == "robot":
            source = EMPTY_ROBOT
        else:
            source = files("ftccad_server").joinpath("start_design.py.txt").read_text("utf-8")
        with self._tx() as db:
            db.execute(
                "INSERT INTO projects (id, name, kind, created_at) VALUES (?,?,?,?)",
                (project_id, name, kind, _now()),
            )
            db.execute(
                "INSERT INTO versions (project_id, n, source, created_at) VALUES (?,1,?,?)",
                (project_id, source, _now()),
            )
        return project_id

    def project_kind(self, project_id: str) -> str:
        """'subsystem' or 'robot'. Raises NotFound."""
        with self._tx(write=False) as db:
            row = db.execute("SELECT kind FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise NotFound("No such project.")
        return row[0]

    def list_projects(self) -> list[dict]:
        with self._tx(write=False) as db:
            rows = db.execute(
                "SELECT p.id, p.name, p.kind, MAX(v.n) FROM projects p "
                "JOIN versions v ON v.project_id = p.id GROUP BY p.id ORDER BY p.rowid"
            ).fetchall()
        return [{"id": i, "name": n, "kind": k, "latest": latest} for i, n, k, latest in rows]

    def get_version(self, project_id: str, n: int | None = None) -> dict:
        with self._tx(write=False) as db:
            self._need_project(db, project_id)
            if n is None:
                row = db.execute(
                    "SELECT n, source, created_at, laptop_id, job_id FROM versions "
                    "WHERE project_id=? ORDER BY n DESC LIMIT 1", (project_id,)
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT n, source, created_at, laptop_id, job_id FROM versions "
                    "WHERE project_id=? AND n=?", (project_id, n)
                ).fetchone()
        if row is None:
            raise NotFound("No such version.")
        return dict(zip(("n", "source", "created_at", "laptop_id", "job_id"), row))

    def keep_version(
        self, project_id: str, base: int, source: str, laptop_id: str, job_id: str | None,
        dismiss_job: bool = False
    ) -> int:
        """`dismiss_job`: the version is what the job offered, so the laptop has dealt with the job."""
        with self._tx() as db:
            self._need_project(db, project_id)
            latest = db.execute(
                "SELECT MAX(n) FROM versions WHERE project_id=?", (project_id,)
            ).fetchone()[0]
            if base != latest:
                raise VersionConflict(latest)
            db.execute(
                "INSERT INTO versions (project_id, n, source, created_at, laptop_id, job_id) "
                "VALUES (?,?,?,?,?,?)",
                (project_id, latest + 1, clean_text(source), _now(), laptop_id, job_id),
            )
            if dismiss_job:   # in the same step, or a kept change could be offered again
                db.execute("UPDATE jobs SET dismissed=1 WHERE id=?", (job_id,))
        return latest + 1

    # drafts and AI sessions

    def save_draft(self, job_id: str, project_id: str, source: str) -> None:
        with self._tx() as db:
            self._need_project(db, project_id)
            db.execute(
                "INSERT INTO drafts (job_id, project_id, source, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET project_id=excluded.project_id, "
                "source=excluded.source, updated_at=excluded.updated_at",
                (job_id, project_id, clean_text(source), _now()),
            )

    def get_session(self, project_id: str, model: str) -> str | None:
        with self._tx(write=False) as db:
            self._need_project(db, project_id)
            row = db.execute(
                "SELECT session_id FROM sessions WHERE project_id=? AND model=?",
                (project_id, model),
            ).fetchone()
        return row[0] if row else None

    def set_session(self, project_id: str, model: str, session_id: str) -> None:
        with self._tx() as db:
            self._need_project(db, project_id)
            db.execute(
                "INSERT INTO sessions (project_id, model, session_id) VALUES (?,?,?) "
                "ON CONFLICT(project_id, model) DO UPDATE SET session_id=excluded.session_id",
                (project_id, model, session_id),
            )

    def clear_session(self, project_id: str, model: str) -> None:
        with self._tx() as db:
            db.execute("DELETE FROM sessions WHERE project_id=? AND model=?", (project_id, model))

    # jobs

    def add_job(self, job_id: str, project_id: str, laptop_id: str) -> None:
        with self._tx() as db:
            self._need_project(db, project_id)
            db.execute(
                "INSERT INTO jobs (id, project_id, laptop_id, state, created_at) VALUES (?,?,?,'queued',?)",
                (job_id, project_id, laptop_id, _now()),
            )

    def set_job_state(self, job_id: str, state: str) -> None:
        """For a job that goes on; `end_job` is for the end."""
        with self._tx() as db:
            db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job_id))

    def end_job(self, job_id: str, state: str, reason: str | None, text: str, proposal: dict | None) -> None:
        """Keeps all that the laptop must see of a finished job. `proposal` is plain JSON data."""
        reason = clean_text(reason) if reason is not None else None
        # Cleaned as a whole: not escaped, so that it also finds what is deep inside.
        offer = clean_text(json.dumps(proposal, ensure_ascii=False)) if proposal else None
        with self._tx() as db:
            db.execute(
                "UPDATE jobs SET state=?, reason=?, text=?, proposal=? WHERE id=?",
                (state, reason, clean_text(text), offer, job_id),
            )

    def get_job(self, job_id: str) -> dict | None:
        with self._tx(write=False) as db:
            row = db.execute(f"SELECT {_JOB} FROM jobs WHERE id=?", (job_id,)).fetchone()
        return _job(row) if row else None

    def fail_running_jobs(self, reason: str) -> None:
        """For the start of the server: nothing that was unfinished goes on."""
        with self._tx() as db:
            db.execute(f"UPDATE jobs SET state='failed', reason=? WHERE NOT {_FINISHED}", (reason,))

    def unseen_results(self) -> list[dict]:
        """Each laptop's newest job of each project, with its text and proposal, unless the laptop
        has dealt with it. A dismissed one does not bring back the one before it."""
        with self._tx(write=False) as db:
            rows = db.execute(
                f"SELECT {_JOB}, text, proposal FROM jobs WHERE {_FINISHED} AND NOT dismissed "
                "AND rowid IN (SELECT MAX(rowid) FROM jobs GROUP BY project_id, laptop_id) "
                "AND laptop_id IN (SELECT id FROM laptops WHERE removed_at IS NULL) ORDER BY rowid"
            ).fetchall()
        return [{**_job(row), "text": row[-2], "proposal": json.loads(row[-1]) if row[-1] else None}
                for row in rows]

    def dismiss_job(self, job_id: str, laptop_id: str) -> None:
        """The laptop has dealt with the job. Does nothing for another laptop's job."""
        with self._tx() as db:
            db.execute("UPDATE jobs SET dismissed=1 WHERE id=? AND laptop_id=?", (job_id, laptop_id))

    # FTC CAD's share of each plan, and its counts

    def get_share(self, cli: str) -> int:
        """In percent of each window of the plan; DEFAULT_SHARE until it is set."""
        from .share import DEFAULT_SHARE   # here: share.py's Share uses the Store
        _need_cli(cli)
        with self._tx(write=False) as db:
            row = db.execute("SELECT percent FROM shares WHERE cli=?", (cli,)).fetchone()
        return row[0] if row else DEFAULT_SHARE

    def set_share(self, cli: str, percent: int) -> None:
        _need_cli(cli)
        if isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
            raise ValueError(f"The share must be a whole number from 0 to 100, not {percent!r}.")
        with self._tx() as db:
            db.execute("INSERT INTO shares (cli, percent) VALUES (?,?) "
                       "ON CONFLICT(cli) DO UPDATE SET percent=excluded.percent", (cli, percent))

    def load_book(self, cli: str) -> dict | None:
        """What `save_book` was given last, None before it."""
        with self._tx(write=False) as db:
            row = db.execute("SELECT book FROM share_books WHERE cli=?", (cli,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_book(self, cli: str, book: dict) -> None:
        """`book` is a ShareBook's saved(), kept as it is. Escaped JSON is plain ASCII, so nothing in it
        needs `clean_text`, and it comes back the same."""
        with self._tx() as db:
            db.execute("INSERT INTO share_books (cli, book, updated_at) VALUES (?,?,?) "
                       "ON CONFLICT(cli) DO UPDATE SET book=excluded.book, updated_at=excluded.updated_at",
                       (cli, json.dumps(book), _now()))
