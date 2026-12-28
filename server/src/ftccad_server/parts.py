"""The FTC part library: goBILDA's and REV's whole catalogues to search, and one call that brings a part's official STEP
file into the file store, once for all laptops.

The lists come from the vendors' sitemaps, at the first start and then weekly. A file is downloaded only when someone
asks for its part. REV's addresses are part numbers, so its product pages are read for names: one a minute, in the
small hours. Searching never waits for any of it: it works in memory. What a vendor sent is read in a thread, so that
the server goes on with everything else meanwhile."""
from __future__ import annotations

import asyncio
import errno
import logging
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
from anyio import to_thread
from starlette.concurrency import iterate_in_threadpool

from .files import FULL, FileRefused, FileStore
from .part_files import NotStep, TooBig, steps_in
from .part_search import Entry, search
from .parts_db import PARTS_DB_NAME, Kept, Part, PartsDb
from .vendor_web import NoAnswer, NotThere, Quiet, Refused, VendorWeb
from .vendors import (
    REV, VENDORS, Asked, Listed, Page, Vendor, key_of, listed, page_address, read_asked, read_page, read_sitemap,
    step_addresses,
)

log = logging.getLogger(__name__)

WAIT_S = 85                             # how long a laptop waits for a part; the download goes on after that
MAX_FILES = 6                           # of one page at once: 10 s apart, they fit in that time
MAX_IN_LINE = 10                        # parts being brought in or waiting for it, of all laptops
MAX_EACH = 3                            # of these, asked for by one person: nobody fills the line for all
NO_STEP_FOR = timedelta(days=1)         # a part without a STEP file is not asked for again
LIST_EVERY = timedelta(days=7)
LIST_RETRY = timedelta(hours=1)         # after a failed list; twice as long each time, up to a day
LEAST_PARTS = {"gobilda": 1000, "rev": 150}   # a first list shorter than this is not the whole catalogue
LEAST_SHARE = 0.6                       # nor is one with so much less than the last
MAX_LISTS = 20
MAX_PARTS = 20_000                      # of one vendor's list (2,104 and 391 on 2026-12-27): every search reads them all
NIGHT = (1, 5)                          # from 1:00 to 5:00 on the Jetson's clock
PAGES_A_NIGHT = 150
PAGE_OLD = timedelta(days=180)
LOOK_EVERY_S = 60                       # for what is due: so one REV page a minute

NOT_A_PART = "That is not a goBILDA or REV part number, or a link to one of their parts."
OFF = "The part library can't be used right now. Ask Vlad to look at the server's log."

_DISK_FULL = (errno.ENOSPC, errno.EDQUOT)


class PartRefused(Exception):
    """A part the server can't bring in: the HTTP status, and the sentence to show."""

    def __init__(self, status: int, sentence: str):
        super().__init__(sentence)
        self.status = status


class PartLibrary:
    def __init__(self, folder: Path, files: FileStore, transport: httpx2.AsyncBaseTransport | None = None,
                 now: Callable[[], float] = time.time, sleep: Callable[[float], Awaitable] = asyncio.sleep):
        """`transport`: the way to the vendors. Without one (the tests, a server on a desk) nothing is ever asked for,
        and only what is here can be found and used."""
        self.folder = Path(folder)
        self.db = PartsDb(self.folder / PARTS_DB_NAME)
        for part in self.folder.glob(".*.part"):   # a download that a power cut broke off
            part.unlink(missing_ok=True)
        self._files, self._now = files, now
        self._web = VendorWeb(self.db, transport, now, sleep) if transport is not None else None
        self._bringing: dict[str, asyncio.Task[str]] = {}   # what is being brought in: the task gives the part's key
        self._asked_by: dict[str, str | None] = {}          # and who asked for it first
        self._one_at_a_time = {vendor: asyncio.Lock() for vendor in VENDORS}
        self._reloading = asyncio.Lock()
        self.db.forget_files(files.has)
        self._parts: dict[str, Part] = {}      # by key, without capitals
        self._entries: dict[str, Entry] = {}
        self._show(*self._load())

    async def close(self) -> None:
        tasks = list(self._bringing.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._web is not None:
            await self._web.close()

    # ---- what a laptop sees ----

    def search(self, q: str, vendor: str | None = None, limit: int = 50) -> dict:
        """GET /parts/search. Without words: the parts that are here, newest first."""
        if "/" in q and (asked := read_asked(q)) is not None:   # a link
            part = self._known(asked)
            keys = [part.key] if part is not None and vendor in (None, part.vendor) else []
        elif q.strip():
            keys = [entry.key for entry in search(self._entries.values(), q, vendor)]
        else:
            here = [part for part in self._parts.values() if part.files and vendor in (None, part.vendor)]
            keys = [part.key for part in sorted(here, key=lambda part: part.fetched_at or "", reverse=True)]
        return {"results": [_shown(self._parts[key.casefold()]) for key in keys[:limit]], "total": len(keys),
                "catalogue": self._catalogue}

    async def fetch(self, key: str | None = None, text: str | None = None, person: str | None = None) -> dict:
        """POST /parts/fetch: the part with its files. `person`: the id of who asks. Raises PartRefused, or FileRefused
        on a full disk."""
        vendor, part, sku, slug = self._named(key, text)
        if part is not None and part.files:
            return _shown(part)
        if self._web is None:
            raise _silent(vendor)
        name = part.key.casefold() if part else f"{vendor.id} {sku or slug}".casefold()
        task = self._bringing.get(name)
        if task is None and len(self._bringing) >= MAX_IN_LINE:
            raise PartRefused(503, "The server is bringing in other parts. Try again in a minute.")
        if task is None and list(self._asked_by.values()).count(person) >= MAX_EACH:
            raise PartRefused(503, f"The server is already bringing in {MAX_EACH} parts for you. Try again when one of "
                                   "them is here.")
        if task is None:   # its own task: it goes on if this laptop leaves, and the next one to ask joins it
            task = self._bringing[name] = asyncio.create_task(self._bring(vendor, part, sku, slug))
            self._asked_by[name] = person
            task.add_done_callback(lambda done: self._brought(name, done))
        done, _ = await asyncio.wait({task}, timeout=WAIT_S)
        if task.cancelled():
            raise PartRefused(503, "The server is restarting. Try again in a minute.")
        if not done:
            raise PartRefused(504, f"{vendor.label} is slow right now. The server goes on with this part: "
                                   "try again in a minute.")
        return _shown(self._parts[task.result().casefold()])

    def _named(self, key: str | None, text: str | None) -> tuple[Vendor, Part | None, str | None, str | None]:
        """(vendor, the part if it is known, or else its number or its page's name)."""
        if key is not None:
            vendor = VENDORS.get(key.partition(":")[0])
            if vendor is None:
                raise PartRefused(400, NOT_A_PART)
            part = self._parts.get(key.casefold()) or self._with_number(vendor, key.partition(":")[2])
            if part is None:
                raise _none_such(vendor)
            return vendor, part, None, None
        asked = read_asked(text or "")
        if asked is None:
            raise PartRefused(400, NOT_A_PART)
        return asked.vendor, self._known(asked), asked.sku, asked.slug

    def _known(self, asked: Asked) -> Part | None:
        if asked.sku is not None:
            return self._with_number(asked.vendor, asked.sku)
        return self._parts.get(key_of(asked.vendor, asked.slug).casefold())

    def _with_number(self, vendor: Vendor, sku: str) -> Part | None:
        found = self.db.with_number(vendor.id, sku)
        return self._parts.get(found.key.casefold()) if found else None

    # ---- bringing a part in ----

    def _brought(self, name: str, task: asyncio.Task[str]) -> None:
        self._bringing.pop(name, None)
        self._asked_by.pop(name, None)
        if not task.cancelled() and (error := task.exception()) is not None:   # read here, as nobody may be waiting
            if not isinstance(error, (PartRefused, FileRefused)):
                log.error("a part could not be brought in", exc_info=error)

    async def _bring(self, vendor: Vendor, part: Part | None, sku: str | None, slug: str | None) -> str:
        """Downloads a part's files and returns its key."""
        async with self._one_at_a_time[vendor.id]:
            try:
                # Looked up again: the one before in line may have brought it.
                known = part is not None
                part = self.db.part(part.key) if known else self.db.with_number(vendor.id, sku) if sku else None
                if known and part is None:   # a new list came meanwhile
                    raise NotThere
                if part is None or not part.files:
                    part = await self._bring_files(vendor, part, sku, slug)
                await self._reload()
                return part.key
            except NotThere:
                raise _none_such(vendor) from None
            except NoAnswer:
                raise _silent(vendor) from None
            except Refused:
                raise PartRefused(502, f"{vendor.label} refused this address. Check the part number or the link.") from None
            except Quiet as quiet:
                raise PartRefused(503, f"{vendor.label} asked the server to wait. "
                                       f"Try again in {_time(quiet.seconds)}.") from None
            except NotStep:
                raise PartRefused(502, f"What {vendor.label} sent for this part is not a STEP file.") from None
            except TooBig:
                raise PartRefused(413, f"{vendor.label}'s file for this part is over 500 MB, "
                                       "the largest the server takes.") from None
            except OSError as error:
                if error.errno in _DISK_FULL:
                    raise FileRefused(507, FULL) from None
                raise

    async def _bring_files(self, vendor: Vendor, part: Part | None, sku: str | None, slug: str | None) -> Part:
        if part is None and slug is not None:
            new = listed(vendor, page_address(vendor, slug))
            read = await self._page(vendor, new.url, typed=True) if new else Page()
            if read.name is None:
                raise NotThere
            self.db.add(vendor.id, new)
            self.db.page_read(new.key, read, self._iso())
            part = self.db.part(new.key)
        if part is not None:
            if part.no_step_at is not None and self._now() - _time_of(part.no_step_at) < NO_STEP_FOR.total_seconds():
                raise _no_step(vendor)
            if part.page_at is None and not part.steps:
                self.db.page_read(part.key, await self._page(vendor, part.url), self._iso())
                part = self.db.part(part.key)
            if len(part.steps) > MAX_FILES:
                await self._reload()   # each of them can be found now
                first = self._first_of(part.steps)
                raise PartRefused(400, f"This {vendor.label} page has {len(part.steps)} parts. Search for the one you "
                                       f"need{f', such as {first}' if first else ''}.")
            sku = part.sku
        given = part.steps if part else []
        kept = [file for url in given for file in await self._file(vendor, url, usual=False)]
        for url in step_addresses(vendor, sku) if sku and not kept else ():
            if url not in given and (kept := await self._file(vendor, url, usual=True, typed=part is None)):
                break
        if not kept:
            if part is None:
                raise PartRefused(404, f"{vendor.label} has no STEP file for a part {sku}.")
            self.db.no_step(part.key, self._iso())
            raise _no_step(vendor)
        twin = self.db.with_number(vendor.id, sku) if sku else None
        if part is None:
            new = Listed(key_of(vendor, sku.casefold()), kept[0].url, sku, sku)
            self.db.add(vendor.id, new, [new.url])
            part = self.db.part(new.key)
        elif twin is not None and twin.key != part.key and twin.url == kept[0].url:
            self.db.drop(twin.key)   # this part, from when only its number was known
        self.db.add_files(part.key, list(dict.fromkeys(kept)), self._iso())
        log.info("brought in %s: %d file(s)", part.key, len(kept))
        return part

    def _first_of(self, urls: list[str]) -> str | None:
        """The number of the first of these files that is a part of its own, on a page with others."""
        numbers = {part.steps[0]: part.sku for part in self._parts.values() if part.on_page and len(part.steps) == 1}
        return next((numbers[url] for url in urls if numbers.get(url)), None)

    async def _page(self, vendor: Vendor, url: str, typed: bool = False) -> Page:
        return await to_thread.run_sync(read_page, vendor, await self._web.page(vendor, url, typed))

    async def _file(self, vendor: Vendor, url: str, usual: bool, typed: bool = False) -> list[Kept]:
        """The STEP files at an address, now in the file store; none if there is nothing. `usual`: the address is
        where the file should be, not one the vendor gave, so a page that says "not found" means nothing there.
        `typed`: it is made of a number that someone typed and nothing here knows (vendor_web.page)."""
        before = self.db.files_from(url)
        if before and all(self._files.has(file.sha256) for file in before):
            return before
        download = self.folder / f".{uuid.uuid4()}.part"
        try:
            await self._web.file(vendor, url, download, typed)
            found = await to_thread.run_sync(steps_in, download, url.rpartition("/")[2])
            for step in found:
                if not self._files.has(step.sha256):
                    await self._files.receive(step.sha256, step.size, _threaded(step.chunks))
            return [Kept(step.name, step.sha256, step.size, url) for step in found]
        except NotThere:
            return []
        except NotStep:
            if usual and await to_thread.run_sync(_is_web_page, download):
                return []
            raise
        finally:
            download.unlink(missing_ok=True)

    # ---- what the server does by itself ----

    async def run(self) -> None:
        """Until it is cancelled, while the server runs."""
        if self._web is None:
            return
        while True:
            await self.keep_up()
            await asyncio.sleep(LOOK_EVERY_S)

    async def keep_up(self) -> None:
        """What is due now: a vendor's list, and at night one of REV's pages."""
        if self._web is None:
            return
        for vendor in VENDORS.values():
            try:
                await self._keep_up(vendor)
            except (NoAnswer, NotThere, Quiet):
                pass   # vendor_web wrote it down; it is tried again when it is due
            except Exception:
                log.exception("the part library's upkeep failed for %s", vendor.label)

    async def _keep_up(self, vendor: Vendor) -> None:
        if self._list_due(vendor):
            try:
                await self._read_list(vendor)
            except BaseException:
                self.db.list_failed(vendor.id, self._iso())
                raise
        here = datetime.fromtimestamp(self._now()).astimezone()
        if vendor is REV and NIGHT[0] <= here.hour < NIGHT[1]:
            await self._read_a_name(vendor, _iso(here.replace(hour=NIGHT[0], minute=0, second=0, microsecond=0)))

    def _list_due(self, vendor: Vendor) -> bool:
        state = self.db.vendor(vendor.id)
        if state.failures:
            wait = min(LIST_RETRY * 2 ** min(state.failures - 1, 5), timedelta(days=1))
            return not self._within(state.tried_at, wait)
        return not self._within(state.read_at, LIST_EVERY)

    def _within(self, at: str | None, time_: timedelta) -> bool:
        """Whether that was less than `time_` ago. A time to come (the clock was wrong) doesn't count."""
        return at is not None and 0 <= self._now() - _time_of(at) < time_.total_seconds()

    async def _read_list(self, vendor: Vendor) -> None:
        lists = await to_thread.run_sync(_product_lists, await self._web.page(vendor, f"{vendor.home}/xmlsitemap.php"))
        found: dict[str, Listed] = {}
        for url in lists:   # half a list is none: any may raise
            await to_thread.run_sync(_read_parts, vendor, await self._web.page(vendor, url), found)
            if len(found) > MAX_PARTS:
                log.warning("%s's list has over %d parts, so it was not taken.", vendor.label, MAX_PARTS)
                self.db.list_failed(vendor.id, self._iso())
                return
        before = self.db.listed(vendor.id)
        if len(found) < (before * LEAST_SHARE if before else LEAST_PARTS[vendor.id]):
            log.warning("%s's list has only %d parts (before: %d), so it was not taken.", vendor.label, len(found), before)
            self.db.list_failed(vendor.id, self._iso())
            return
        await to_thread.run_sync(self.db.replace_list, vendor.id, list(found.values()), self._iso())
        await self._reload()
        log.info("read %s's list: %d parts", vendor.label, len(found))

    async def _read_a_name(self, vendor: Vendor, tonight: str) -> None:
        if self.db.pages_tried(vendor.id, tonight) >= PAGES_A_NIGHT:
            return
        part = self.db.next_page(vendor.id, tonight, _iso(datetime.fromtimestamp(self._now(), UTC) - PAGE_OLD))
        if part is None:
            return
        try:
            read = await self._page(vendor, part.url)
        except NotThere:
            read = Page()   # nothing to read, and nothing to ask for again
        except NoAnswer:
            self.db.page_failed(part.key, self._iso())
            raise
        self.db.page_read(part.key, read, self._iso())
        await self._reload()

    # ---- in memory ----

    async def _reload(self) -> None:
        async with self._reloading:   # one after the other: a later one never shows less
            self._show(*await to_thread.run_sync(self._load))

    def _load(self) -> tuple[dict[str, Part], dict[str, Entry], list[dict]]:
        parts = {part.key.casefold(): part for part in self.db.parts()}
        entries = {}
        for key, part in parts.items():
            old = self._entries.get(key)
            same = old is not None and (old.name, old.sku, old.fetched) == (part.name, part.sku, part.fetched_at)
            entries[key] = old if same else Entry(part.key, part.vendor, part.name, part.sku, part.fetched_at)
        counts = Counter(part.vendor for part in parts.values())
        catalogue = []
        for vendor in VENDORS.values():
            read = self.db.vendor(vendor.id).read_at
            catalogue.append({"vendor": vendor.id, "label": vendor.label, "count": counts[vendor.id],
                              "read_on": f"{datetime.fromisoformat(read).astimezone():%Y-%m-%d}" if read else None})
        return parts, entries, catalogue

    def _show(self, parts: dict[str, Part], entries: dict[str, Entry], catalogue: list[dict]) -> None:
        self._parts, self._entries, self._catalogue = parts, entries, catalogue

    def _iso(self) -> str:
        return _iso(datetime.fromtimestamp(self._now(), UTC))


class NoPartLibrary:
    """In the library's place while its database can't be used. Nothing else on the server needs it."""

    def search(self, *args, **options) -> dict:
        raise PartRefused(503, OFF)

    async def fetch(self, *args, **options) -> dict:
        raise PartRefused(503, OFF)

    async def run(self) -> None:
        pass

    async def close(self) -> None:
        pass


def open_library(folder: Path, files: FileStore,
                 transport: httpx2.AsyncBaseTransport | None) -> PartLibrary | NoPartLibrary:
    """The library; never an error, because the server must start whatever is wrong with parts.db: another user's
    file, locked, no room, or broken in a way that parts_db.py does not see."""
    try:
        return PartLibrary(folder, files, transport)
    except Exception as error:
        log.error("The part library is off, because %s can't be used. Everything else works. When the file is in order, "
                  "restart the server.", Path(folder) / PARTS_DB_NAME, exc_info=error)
        return NoPartLibrary()


def _iso(at: datetime) -> str:
    return at.astimezone(UTC).isoformat(timespec="milliseconds")   # one form, so that they sort as text


def _time_of(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def _shown(part: Part) -> dict:
    return {"key": part.key, "vendor": part.vendor, "name": part.name, "sku": part.sku, "url": part.url,
            "files": [{"name": file.name, "file": file.sha256, "bytes": file.bytes} for file in part.files]}


def _none_such(vendor: Vendor) -> PartRefused:
    return PartRefused(404, f"{vendor.label} has no such part.")


def _no_step(vendor: Vendor) -> PartRefused:
    return PartRefused(404, f"{vendor.label} has no STEP file for this part.")


def _silent(vendor: Vendor) -> PartRefused:
    return PartRefused(502, f"{vendor.label} did not answer. Try again in a few minutes.")


def _time(seconds: float) -> str:
    minutes = max(1, -int(-seconds // 60))   # rounded up
    if minutes < 100:
        return f"{minutes} minute{'' if minutes == 1 else 's'}"
    return f"{-(-minutes // 60)} hours"


def _product_lists(index: bytes) -> list[str]:
    return [url for url in read_sitemap(index) if "type=products" in url][:MAX_LISTS]


def _read_parts(vendor: Vendor, xml: bytes, found: dict[str, Listed]) -> None:
    """Adds the parts of one list to `found`, by key without capitals; a little over MAX_PARTS it stops."""
    for address in read_sitemap(xml):
        if (part := listed(vendor, address)) is not None:
            found.setdefault(part.key.casefold(), part)
            if len(found) > MAX_PARTS:
                return


def _is_web_page(path: Path) -> bool:
    """Whether it starts as one, after any comments. Comment by comment and not with one pattern for all of them: that
    can group 40 comments in 2**40 ways, and tries them all while it holds Python's lock."""
    with path.open("rb") as file:
        start = file.read(2000).lstrip().lower()
    while start.startswith(b"<!--"):
        start = start.partition(b"-->")[2].lstrip()
    return start.startswith((b"<!doctype html", b"<html"))


async def _threaded(chunks: Callable) -> AsyncIterator[bytes]:
    async for chunk in iterate_in_threadpool(chunks()):
        yield chunk
