"""Projects, versions, jobs, people and their laptop keys, and FTC CAD's share of each plan, in one
SQLite file.

SQLite can't store half an emoji, and one would lose everything that is saved with it. So all text
from outside goes through `clean_text` here, whoever calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
from typing import Literal

from .protocol import clean_text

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


class VersionConflict(Exception):
    def __init__(self, latest: int):
        super().__init__(f"The project is already at version {latest}.")
        self.latest = latest


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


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

    # laptops

    def add_laptop(self, name: str) -> str:
        """A laptop of the owner (made "Vlad" if there is none yet), until invites replace this."""
        name = clean_text(name).strip()
        if not name:
            raise ValueError("The laptop needs a name.")
        key = secrets.token_urlsafe(32)
        with self._tx() as db:
            person = _owner(db)
            try:
                db.execute(
                    "INSERT INTO laptops (id, name, key_hash, created_at, person_id) VALUES (?,?,?,?,?)",
                    (str(uuid.uuid4()), name, _hash(key), _now(), person),
                )
            except sqlite3.IntegrityError:
                raise NameInUse(f"A laptop named {name!r} already exists.") from None
        return key

    def laptop_for_key(self, key: str) -> str | None:
        with self._tx(write=False) as db:
            row = db.execute(
                "SELECT id FROM laptops WHERE key_hash=? AND removed_at IS NULL", (_hash(key),)
            ).fetchone()
        return row[0] if row else None

    def has_laptop(self, laptop_id: str) -> bool:
        """False also after it was removed."""
        with self._tx(write=False) as db:
            row = db.execute("SELECT 1 FROM laptops WHERE id=? AND removed_at IS NULL", (laptop_id,)).fetchone()
        return row is not None

    def remove_laptop(self, name: str) -> bool:
        name = clean_text(name).strip()
        with self._tx() as db:
            cur = db.execute(
                "UPDATE laptops SET removed_at=? WHERE name=? AND removed_at IS NULL",
                (_now(), name),
            )
        return cur.rowcount > 0

    # projects and versions

    def create_project(self, name: str, kind: Literal["subsystem", "robot"]) -> str:
        name = clean_text(name).strip()
        if not name:
            raise ValueError("The project needs a name.")
        if kind not in ("subsystem", "robot"):
            raise ValueError("The kind must be 'subsystem' or 'robot'.")
        project_id = str(uuid.uuid4())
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
