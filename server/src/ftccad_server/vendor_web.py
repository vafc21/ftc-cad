"""Asks the vendors' websites, politely: under the server's own name, one request at a time to each vendor and at least
10 s after the last one ended, also across restarts and for all laptops together. When a vendor asks for quiet it gets
it. Every address, redirects too, must pass `vendors.allowed`."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin

import httpx2
from anyio import to_thread

from . import files
from .files import FULL, FileRefused
from .part_files import TooBig
from .parts_db import PartsDb
from .vendors import VENDORS, Vendor, allowed

log = logging.getLogger(__name__)

AGENT = "ftc-cad-server/0.1 (part library of an FTC robot team's CAD app; one request at a time, 10 s apart)"
SPACING_S = 10.5         # their robots.txt asks named crawlers for 10
MAX_PAGE = 10_000_000    # bytes of a page or a sitemap
PAGE_S = 40              # for a whole page
FILE_S = 600             # for a whole file
MAX_REDIRECTS = 3
QUIET_S = 900            # after "too many requests" without a time
QUIET_BOUNDS_S = (60, 86400)
REFUSED_S = 3600         # after a 403: the website doesn't want these requests, or not this one


def network() -> httpx2.AsyncBaseTransport:
    """The real way to the vendors. Only `ftccad-server serve` uses it."""
    return httpx2.AsyncHTTPTransport(trust_env=False)


class NotThere(Exception):
    """The vendor has nothing at this address."""


class Refused(Exception):
    """The vendor refuses this one address, which someone typed."""


class NoAnswer(Exception):
    """The vendor can't be reached, or answers with an error."""


class Quiet(Exception):
    """The vendor asked for no more requests for `seconds`."""

    def __init__(self, seconds: float):
        super().__init__(seconds)
        self.seconds = seconds


class VendorWeb:
    def __init__(self, db: PartsDb, transport: httpx2.AsyncBaseTransport, now: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable] = asyncio.sleep):
        self._db, self._now, self._sleep = db, now, sleep
        self._http = httpx2.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                        headers={"User-Agent": AGENT}, timeout=httpx2.Timeout(30, connect=15))
        self._turns = {vendor: asyncio.Lock() for vendor in VENDORS}
        self._refused_until: dict[str, float] = {}   # typed addresses that got a 403

    async def close(self) -> None:
        await self._http.aclose()

    async def page(self, vendor: Vendor, url: str, typed: bool = False) -> bytes:
        """`typed`: someone typed this address, or the number it is made of, and nothing here knows it. A 403 then
        refuses only this address (Refused): anyone could close the shop for all with a link that its guard dislikes."""
        body = bytearray()
        async with self._answer(vendor, url, PAGE_S, "gzip", typed) as answer:
            async for chunk in answer.aiter_bytes():
                body += chunk
                if len(body) > MAX_PAGE:
                    raise NoAnswer
        return bytes(body)

    async def file(self, vendor: Vendor, url: str, path: Path, typed: bool = False) -> None:
        """Downloads to `path`, which the caller deletes. Nothing is asked for while the disk is almost full. `typed`:
        see `page`."""
        _need_room(path.parent, 0)
        async with self._answer(vendor, url, FILE_S, "identity", typed) as answer:
            length = answer.headers.get("content-length", "")
            if length.isdecimal():
                if int(length) > files.MAX_FILE_BYTES:
                    raise TooBig
                _need_room(path.parent, int(length))
            count = 0
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                async for chunk in answer.aiter_bytes(files.CHUNK):
                    count += len(chunk)
                    if count > files.MAX_FILE_BYTES:
                        raise TooBig
                    await to_thread.run_sync(file.write, chunk)

    @asynccontextmanager
    async def _answer(self, vendor: Vendor, url: str, limit_s: float, encoding: str,
                      typed: bool) -> AsyncIterator[httpx2.Response]:
        """The vendor's 200 to a GET, with its body still to be read. Follows redirects within the vendor's pages."""
        first = url
        if typed and self._refused_until.get(first, 0) > self._now():
            raise Refused
        for _ in range(1 + MAX_REDIRECTS):
            if not allowed(vendor, url):
                raise NotThere
            async with self._turn(vendor):
                try:
                    async with asyncio.timeout(limit_s), self._http.stream(
                            "GET", url, headers={"Accept-Encoding": encoding}) as answer:
                        if answer.status_code == 200:
                            yield answer
                            return
                        if typed and answer.status_code == 403:
                            self._refuse(vendor, first)
                        to = self._refused(vendor, answer)
                except (httpx2.HTTPError, httpx2.InvalidURL, TimeoutError) as error:
                    log.warning("%s did not answer: %s", vendor.label, type(error).__name__)
                    raise NoAnswer from None
                finally:
                    self._http.cookies.clear()
            try:
                url = urljoin(url, to)
            except ValueError:
                raise NotThere from None
        raise NotThere

    @asynccontextmanager
    async def _turn(self, vendor: Vendor) -> AsyncIterator[None]:
        async with self._turns[vendor.id]:
            state = self._db.vendor(vendor.id)
            if (left := state.quiet_until - self._now()) > 0:
                raise Quiet(min(left, QUIET_BOUNDS_S[1]))
            # Within bounds whatever the clock did: a Jetson without a battery starts in the past.
            await self._sleep(min(max(state.asked + SPACING_S - self._now(), 0), SPACING_S))
            self._db.asked(vendor.id, self._now())   # before, in case the power goes meanwhile
            try:
                yield
            finally:
                self._db.asked(vendor.id, self._now())

    def _refuse(self, vendor: Vendor, url: str) -> None:
        now = self._now()
        self._refused_until = {url: until for url, until in self._refused_until.items() if until > now}
        self._refused_until[url] = now + REFUSED_S
        log.warning("%s answered 403 for an address that someone typed: it is not asked for again for %d s.",
                    vendor.label, REFUSED_S)
        raise Refused

    def _refused(self, vendor: Vendor, answer: httpx2.Response) -> str:
        """Where a redirect leads; raises for every other answer."""
        status = answer.status_code
        if status in (301, 302, 303, 307, 308) and "location" in answer.headers:
            return answer.headers["location"]
        if status in (404, 410):
            raise NotThere
        if status in (403, 429, 503):
            seconds = REFUSED_S if status == 403 else self._wait_asked(answer.headers.get("retry-after", ""))
            self._db.quiet(vendor.id, self._now() + seconds)
            log.warning("%s answered %d: no requests to it for %d s.", vendor.label, status, seconds)
            raise Quiet(seconds)
        log.warning("%s answered %d.", vendor.label, status)
        raise NoAnswer

    def _wait_asked(self, text: str) -> float:
        """Retry-After, in seconds or as a date."""
        if text.isdecimal():
            seconds = float(text)
        else:
            try:
                seconds = parsedate_to_datetime(text).timestamp() - self._now()
            except ValueError:
                seconds = QUIET_S
        return min(max(seconds, QUIET_BOUNDS_S[0]), QUIET_BOUNDS_S[1])


def _need_room(folder: Path, length: int) -> None:
    if shutil.disk_usage(folder).free - length < files.MIN_FREE_BYTES:
        raise FileRefused(507, FULL)
