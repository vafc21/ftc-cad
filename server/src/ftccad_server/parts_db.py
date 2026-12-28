"""parts.db, a small database of its own beside the server's: the vendors' lists of parts, what their pages said, which
STEP files came from where and when, and when each vendor was last asked. The lists can be made again, so a file that
can't be read is put aside. One that can't be opened stays, and the server runs without the library (parts.open_library)."""
from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from .store import _checked_copy
from .vendors import Listed, Page

log = logging.getLogger(__name__)

PARTS_DB_NAME = "parts.db"
LAYOUT = 1
BUSY_S = 5

_TABLES = """
CREATE TABLE vendors(
    id TEXT PRIMARY KEY,
    read_at TEXT,                 -- its list, last read whole
    tried_at TEXT,                -- and last asked for
    failures INTEGER NOT NULL DEFAULT 0,   -- in a row
    asked REAL NOT NULL DEFAULT 0,         -- the end of the last request of any kind (seconds, as time.time)
    quiet_until REAL NOT NULL DEFAULT 0);  -- it asked for no requests until then
CREATE TABLE parts(
    key TEXT PRIMARY KEY COLLATE NOCASE,
    vendor TEXT NOT NULL,
    url TEXT NOT NULL,
    name TEXT NOT NULL,
    sku TEXT COLLATE NOCASE,
    on_page TEXT COLLATE NOCASE,  -- the key of the page that lists it with others; NULL: a page of its own
    listed INTEGER NOT NULL,      -- in the vendor's list now
    page_at TEXT,                 -- its page was read
    page_tried_at TEXT,           -- or asked for
    steps TEXT NOT NULL DEFAULT '[]',      -- the addresses of its STEP files, as its page gave them
    no_step_at TEXT,              -- the vendor had none then
    fetched_at TEXT);             -- its files came
CREATE INDEX parts_by_number ON parts(vendor, sku);
CREATE TABLE part_files(
    key TEXT NOT NULL COLLATE NOCASE,
    n INTEGER NOT NULL,
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    url TEXT NOT NULL,            -- where it was downloaded
    at TEXT NOT NULL,             -- and when
    PRIMARY KEY(key, n));
CREATE INDEX part_files_by_source ON part_files(url);
"""


class Kept(NamedTuple):
    """A STEP file of a part in the file store."""
    name: str
    sha256: str
    bytes: int
    url: str


@dataclass(frozen=True)
class Part:
    key: str
    vendor: str
    url: str
    name: str
    sku: str | None
    on_page: str | None
    listed: bool
    page_at: str | None
    steps: list[str]
    no_step_at: str | None
    fetched_at: str | None
    files: list[Kept] = field(default_factory=list)


@dataclass(frozen=True)
class VendorState:
    read_at: str | None = None
    tried_at: str | None = None
    failures: int = 0
    asked: float = 0.0
    quiet_until: float = 0.0


_PART = "key, vendor, url, name, sku, on_page, listed, page_at, steps, no_step_at, fetched_at"


class PartsDb:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self._prepare()
        except sqlite3.OperationalError:   # locked, no room, or another user's: not a broken file
            raise
        except sqlite3.DatabaseError:
            aside = self.path.with_name(f"parts-unreadable-{datetime.now(UTC):%Y%m%d-%H%M%S}.db")
            self.path.replace(aside)
            log.warning("The part library's database could not be read. It is now %s, and a new one is made.", aside.name)
            self._prepare()

    def _prepare(self) -> None:
        with self._open() as db:
            layout = db.execute("PRAGMA user_version").fetchone()[0]
            if layout == 0:
                db.executescript(f"BEGIN; {_TABLES} PRAGMA user_version = {LAYOUT}; COMMIT;")
            elif layout != LAYOUT:
                raise sqlite3.DatabaseError("another layout")
            db.execute("SELECT count(*) FROM parts").fetchone()
        self.path.chmod(0o600)

    @contextmanager
    def _open(self):
        """One transaction, on a connection of its own, so any thread may use it."""
        with closing(sqlite3.connect(self.path, timeout=BUSY_S)) as db, db:
            yield db

    # ---- vendors ----

    def vendor(self, vendor: str) -> VendorState:
        with self._open() as db:
            row = db.execute("SELECT read_at, tried_at, failures, asked, quiet_until FROM vendors WHERE id = ?",
                             (vendor,)).fetchone()
        return VendorState(*row) if row else VendorState()

    def _set_vendor(self, db: sqlite3.Connection, vendor: str, **values) -> None:
        db.execute("INSERT OR IGNORE INTO vendors(id) VALUES (?)", (vendor,))
        names = ", ".join(f"{name} = ?" for name in values)
        db.execute(f"UPDATE vendors SET {names} WHERE id = ?", (*values.values(), vendor))

    def asked(self, vendor: str, at: float) -> None:
        with self._open() as db:
            self._set_vendor(db, vendor, asked=at)

    def quiet(self, vendor: str, until: float) -> None:
        with self._open() as db:
            self._set_vendor(db, vendor, quiet_until=until)

    def list_failed(self, vendor: str, at: str) -> None:
        with self._open() as db:
            self._set_vendor(db, vendor, tried_at=at)
            db.execute("UPDATE vendors SET failures = failures + 1 WHERE id = ?", (vendor,))

    # ---- the list ----

    def listed(self, vendor: str) -> int:
        """How many pages the vendor's list had."""
        with self._open() as db:
            return db.execute("SELECT count(*) FROM parts WHERE vendor = ? AND listed", (vendor,)).fetchone()[0]

    def replace_list(self, vendor: str, new: Iterable[Listed], at: str) -> None:
        """The vendor's list as it is now. What was fetched stays, and so does what pages said."""
        with self._open() as db:
            db.execute("UPDATE parts SET listed = 0 WHERE vendor = ?", (vendor,))
            db.executemany(
                "INSERT INTO parts(key, vendor, url, name, sku, listed) VALUES (?, ?, ?, ?, ?, 1) "
                "ON CONFLICT(key) DO UPDATE SET listed = 1, url = excluded.url, on_page = NULL, "
                "name = CASE WHEN page_at IS NULL AND on_page IS NULL AND fetched_at IS NULL THEN excluded.name "
                "ELSE name END, sku = coalesce(sku, excluded.sku)",
                [(part.key, vendor, part.url, part.name, part.sku) for part in new])
            db.execute("DELETE FROM parts WHERE vendor = ? AND NOT listed AND fetched_at IS NULL AND (on_page IS NULL "
                       "OR on_page NOT IN (SELECT key FROM parts WHERE listed))", (vendor,))
            self._set_vendor(db, vendor, read_at=at, tried_at=at, failures=0)

    def add(self, vendor: str, part: Listed, steps: Iterable[str] = ()) -> None:
        """A part the list doesn't have, because someone named it. It stays only if a file comes of it. `steps`: where
        its files are, if that is all there is to know of it."""
        with self._open() as db:
            db.execute("INSERT OR IGNORE INTO parts(key, vendor, url, name, sku, listed, steps) "
                       "VALUES (?, ?, ?, ?, ?, 0, ?)",
                       (part.key, vendor, part.url, part.name, part.sku, json.dumps(list(steps))))

    # ---- parts ----

    def part(self, key: str) -> Part | None:
        return next(iter(self._parts("WHERE key = ?", key)), None)

    def with_number(self, vendor: str, sku: str) -> Part | None:
        """The part with this number: the one that is here already, else the one with a page of its own."""
        return next(iter(self._parts("WHERE vendor = ? AND sku = ? "
                                     "ORDER BY fetched_at IS NULL, on_page IS NOT NULL, rowid LIMIT 1", vendor, sku)), None)

    def parts(self) -> list[Part]:
        return self._parts("ORDER BY rowid")

    def _parts(self, which: str, *values) -> list[Part]:
        with self._open() as db:
            rows = db.execute(f"SELECT {_PART} FROM parts {which}", values).fetchall()
            files: dict[str, list[Kept]] = {}
            one = (rows[0][0],) if len(rows) == 1 else ()
            for key, *kept in db.execute("SELECT key, name, sha256, bytes, url FROM part_files "
                                         f"{'WHERE key = ?' if one else ''} ORDER BY key, n", one):
                files.setdefault(key.casefold(), []).append(Kept(*kept))
        return [Part(*row[:6], bool(row[6]), row[7], json.loads(row[8]), *row[9:], files.get(row[0].casefold(), []))
                for row in rows]

    # ---- pages ----

    def page_read(self, key: str, page: Page, at: str) -> None:
        """What a part's page said. The parts of a page with several become parts of their own."""
        with self._open() as db:
            db.execute("UPDATE parts SET page_at = ?, page_tried_at = ?, name = coalesce(?, name), "
                       "sku = coalesce(?, sku), steps = ? WHERE key = ?",
                       (at, at, page.name, page.sku, json.dumps([step.url for step in page.steps]), key))
            row = db.execute("SELECT vendor, url FROM parts WHERE key = ?", (key,)).fetchone()
            if row is None or len(page.steps) < 2:
                return
            vendor, url = row
            db.executemany(
                "INSERT INTO parts(key, vendor, url, name, sku, on_page, listed, steps) VALUES (?, ?, ?, ?, ?, ?, 0, ?) "
                "ON CONFLICT(key) DO UPDATE SET name = excluded.name, steps = excluded.steps, "
                "url = CASE WHEN listed THEN url ELSE excluded.url END, "
                "on_page = CASE WHEN listed THEN NULL ELSE excluded.on_page END WHERE page_at IS NULL",
                [(f"{vendor}:{step.sku.casefold()}", vendor, url, step.name, step.sku, key, json.dumps([step.url]))
                 for step in page.steps if step.sku])

    def page_failed(self, key: str, at: str) -> None:
        with self._open() as db:
            db.execute("UPDATE parts SET page_tried_at = ? WHERE key = ?", (at, key))

    def pages_tried(self, vendor: str, since: str) -> int:
        with self._open() as db:
            return db.execute("SELECT count(*) FROM parts WHERE vendor = ? AND page_tried_at >= ?",
                              (vendor, since)).fetchone()[0]

    def next_page(self, vendor: str, tonight: str, old: str) -> Part | None:
        """The next page to read: never read, or not since `old`; and not asked for since `tonight`."""
        return next(iter(self._parts(
            "WHERE vendor = ? AND listed AND (page_at IS NULL OR page_at < ?) "
            "AND (page_tried_at IS NULL OR page_tried_at < ?) "
            "ORDER BY page_at IS NOT NULL, page_tried_at IS NOT NULL, rowid LIMIT 1", vendor, old, tonight)), None)

    # ---- files ----

    def files_from(self, url: str) -> list[Kept]:
        """What was downloaded from an address before, whichever part it was for."""
        with self._open() as db:
            rows = db.execute("SELECT name, sha256, bytes, url FROM part_files WHERE url = ? AND key = "
                              "(SELECT key FROM part_files WHERE url = ? LIMIT 1) ORDER BY n", (url, url)).fetchall()
        return [Kept(*row) for row in rows]

    def add_files(self, key: str, kept: list[Kept], at: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM part_files WHERE key = ?", (key,))
            db.executemany("INSERT INTO part_files(key, n, name, sha256, bytes, url, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           [(key, n, *file, at) for n, file in enumerate(kept)])
            db.execute("UPDATE parts SET fetched_at = ?, no_step_at = NULL WHERE key = ?", (at, key))

    def no_step(self, key: str, at: str) -> None:
        with self._open() as db:
            db.execute("UPDATE parts SET no_step_at = ? WHERE key = ?", (at, key))

    def drop(self, key: str) -> None:
        """A part that is there twice: found by its number first, and now by its page."""
        with self._open() as db:
            db.execute("DELETE FROM part_files WHERE key = ?", (key,))
            db.execute("DELETE FROM parts WHERE key = ?", (key,))

    def forget_files(self, has: Callable[[str], bool]) -> None:
        """Parts with a file that is no longer in the store (an older backup was put back) count as not fetched."""
        with self._open() as db:
            gone = {key for key, sha256 in db.execute("SELECT key, sha256 FROM part_files") if not has(sha256)}
            for key in gone:
                db.execute("DELETE FROM part_files WHERE key = ?", (key,))
                db.execute("UPDATE parts SET fetched_at = NULL WHERE key = ?", (key,))


def backup_parts(path: Path, folder: Path) -> None:
    """A checked copy of parts.db in the backup folder, in place of the last one: it says which part each STEP file
    is, and where it came from."""
    if not Path(path).exists():
        return
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    _checked_copy(Path(path), folder / PARTS_DB_NAME)
