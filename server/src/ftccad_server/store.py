"""Projects, versions, jobs and laptop keys, in one SQLite file.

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


def _job(row: tuple) -> dict:
    return dict(zip(_JOB.split(", "), row))


class Store:
    """Safe to use from several threads: every call opens its own connection."""

    def __init__(self, path: Path, busy_timeout_s: float = BUSY_TIMEOUT_S):
        self.path = Path(path)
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
        db = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_S)
        try:
            db.execute("PRAGMA journal_mode=WAL").fetchone()  # kept in the file from now on
            db.executescript(SCHEMA)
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

    def _need_project(self, db, project_id: str) -> None:
        if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise NotFound("No such project.")

    # laptops

    def add_laptop(self, name: str) -> str:
        name = clean_text(name).strip()
        if not name:
            raise ValueError("The laptop needs a name.")
        key = secrets.token_urlsafe(32)
        with self._tx() as db:
            try:
                db.execute(
                    "INSERT INTO laptops (id, name, key_hash, created_at) VALUES (?,?,?,?)",
                    (str(uuid.uuid4()), name, _hash(key), _now()),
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
