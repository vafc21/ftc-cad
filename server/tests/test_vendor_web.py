"""How the server asks the vendors' websites: one request at a time, 10 s apart, also across restarts; it waits when
they say so and never leaves their own pages. A stand-in answers instead of the network, on a clock of its own."""
import asyncio
import shutil
from datetime import UTC, datetime
from email.utils import format_datetime
from types import SimpleNamespace

import httpx2
import pytest

from ftccad_server import files as files_module
from ftccad_server import vendor_web
from ftccad_server.files import FileRefused
from ftccad_server.part_files import TooBig
from ftccad_server.parts_db import PartsDb
from ftccad_server.vendor_web import NoAnswer, NotThere, Quiet, VendorWeb
from ftccad_server.vendors import GOBILDA, REV

PART = "https://www.gobilda.com/a-part/"
HUB = "https://www.revrobotics.com/rev-31-1595/"


class Site:
    """Stands in for the network and for time: `answers` by address, every request with its time in `asked`."""

    def __init__(self):
        self.answers, self.asked, self.requests = {}, [], []
        self.now, self.takes = 1_800_000_000.0, 0.0   # takes: how long each answer needs

    async def answer(self, request):
        self.asked.append((round(self.now - 1_800_000_000.0, 3), str(request.url)))
        self.requests.append(request)
        self.now += self.takes
        answer = self.answers.get(str(request.url), 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx2.Response(answer)
        if isinstance(answer, bytes):
            return httpx2.Response(200, content=answer)
        return httpx2.Response(answer[0], headers=answer[1], content=answer[2] if len(answer) > 2 else b"")

    async def sleep(self, seconds):
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)

    def web(self, db):
        return VendorWeb(db, httpx2.MockTransport(self.answer), lambda: self.now, self.sleep)


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def db(tmp_path):
    return PartsDb(tmp_path / "parts" / "parts.db")


async def test_requests_to_one_vendor_are_10_s_apart_and_each_vendor_waits_alone(site, db):
    site.answers = {PART: b"part", HUB: b"hub"}
    web = site.web(db)
    assert await web.page(GOBILDA, PART) == b"part"
    assert await web.page(REV, HUB) == b"hub"
    await web.page(GOBILDA, PART)
    first, hub, second = (at for at, _ in site.asked)
    assert (first, hub) == (0, 0)
    assert 10 <= second < 12


async def test_the_10_s_count_from_the_end_of_the_last_answer(site, db):
    site.answers, site.takes = {PART: b"part"}, 60.0
    web = site.web(db)
    await web.page(GOBILDA, PART)
    await web.page(GOBILDA, PART)
    assert site.asked[1][0] >= 70


async def test_requests_at_once_wait_in_line(site, db):
    site.answers = {PART: b"part"}
    web = site.web(db)
    await asyncio.gather(*(web.page(GOBILDA, PART) for _ in range(4)))
    times = [at for at, _ in site.asked]
    assert all(later - earlier >= 10 for earlier, later in zip(times, times[1:]))


async def test_the_wait_outlives_a_restart(site, db):
    site.answers = {PART: b"part"}
    await site.web(db).page(GOBILDA, PART)
    site.now += 3
    await site.web(PartsDb(db.path)).page(GOBILDA, PART)
    assert site.asked[1][0] >= 10


async def test_a_clock_set_back_never_waits_for_hours(site, db):
    site.answers = {PART: b"part"}
    await site.web(db).page(GOBILDA, PART)
    site.now -= 86400   # a Jetson without a battery starts in the past
    started = site.now
    await site.web(db).page(GOBILDA, PART)
    assert 10 <= site.now - started < 12


async def test_a_failed_request_counts_too(site, db):
    site.answers = {PART: httpx2.ConnectError("no network")}
    web = site.web(db)
    for _ in range(2):
        with pytest.raises(NoAnswer):
            await web.page(GOBILDA, PART)
    assert site.asked[1][0] >= 10


async def test_the_server_says_what_it_is_and_keeps_no_cookies(site, db):
    site.answers = {PART: (200, {"set-cookie": "visitor=7"}, b"part")}
    web = site.web(db)
    await web.page(GOBILDA, PART)
    await web.page(GOBILDA, PART)
    agent = site.requests[0].headers["user-agent"]
    assert agent.startswith("ftc-cad") and "FTC" in agent and "Mozilla" not in agent and "@" not in agent
    assert "cookie" not in site.requests[1].headers


@pytest.mark.parametrize("status, headers, waits", [
    (429, {"retry-after": "120"}, 120), (503, {"retry-after": "5"}, 60), (429, {}, 900), (503, {}, 900),
    (429, {"retry-after": "soon"}, 900), (429, {"retry-after": "99999999"}, 86400), (403, {}, 3600),
    (429, {"retry-after": format_datetime(datetime.fromtimestamp(1_800_000_600, UTC), usegmt=True)}, 600),
])
async def test_a_vendor_that_asks_for_quiet_gets_it_also_after_a_restart(site, db, status, headers, waits):
    site.answers = {PART: (status, headers), HUB: b"hub"}
    with pytest.raises(Quiet) as quiet:
        await site.web(db).page(GOBILDA, PART)
    assert quiet.value.seconds == pytest.approx(waits, abs=1)
    site.answers[PART] = b"part"
    site.now += waits - 5
    web = site.web(PartsDb(db.path))
    with pytest.raises(Quiet):
        await web.page(GOBILDA, PART)
    assert len(site.asked) == 1                     # not even asked
    assert await web.page(REV, HUB) == b"hub"       # the other vendor said nothing
    site.now += 10
    assert await web.page(GOBILDA, PART) == b"part"


@pytest.mark.parametrize("status, error", [(404, NotThere), (410, NotThere), (500, NoAnswer), (401, NoAnswer)])
async def test_other_answers(site, db, status, error):
    site.answers = {PART: status}
    with pytest.raises(error):
        await site.web(db).page(GOBILDA, PART)


async def test_redirects_stay_with_the_vendor_and_wait_their_10_s(site, db):
    site.answers = {PART: (301, {"location": "/new-place/"}), "https://www.gobilda.com/new-place/": b"moved"}
    web = site.web(db)
    assert await web.page(GOBILDA, PART) == b"moved"
    assert site.asked[1][0] >= 10


@pytest.mark.parametrize("to", ["https://evil.example/a-part/", "http://www.gobilda.com/a-part/", "//evil.example/x",
                                "https://www.revrobotics.com/rev-31-1595/", "/search.php?q=1", "file:///etc/passwd",
                                "https://127.0.0.1:8788/", "https://[bad"])
async def test_a_redirect_elsewhere_is_not_followed(site, db, to):
    site.answers = {PART: (302, {"location": to})}
    with pytest.raises(NotThere):
        await site.web(db).page(GOBILDA, PART)
    assert len(site.asked) == 1


async def test_redirects_in_a_ring_end(site, db):
    site.answers = {PART: (302, {"location": PART})}
    with pytest.raises(NotThere):
        await site.web(db).page(GOBILDA, PART)
    assert len(site.asked) <= 4


async def test_a_forbidden_address_is_never_asked_for(site, db):
    with pytest.raises(NotThere):
        await site.web(db).page(GOBILDA, "https://www.gobilda.com/search.php?q=1")
    assert site.asked == []


async def test_a_page_too_long_to_be_one_is_dropped(site, db, monkeypatch):
    monkeypatch.setattr(vendor_web, "MAX_PAGE", 10)
    site.answers = {PART: b"x" * 11}
    with pytest.raises(NoAnswer):
        await site.web(db).page(GOBILDA, PART)


# ---- files ----

ZIP = "https://www.gobilda.com/content/step_files/1120-0011-0288.zip"


async def test_a_file_is_written_as_it_came(site, db, tmp_path):
    site.answers = {ZIP: b"PK" * 3_000_000}   # more than one chunk
    await site.web(db).file(GOBILDA, ZIP, tmp_path / "download")
    assert (tmp_path / "download").read_bytes() == b"PK" * 3_000_000
    assert (tmp_path / "download").stat().st_mode & 0o777 == 0o600


async def test_a_file_over_the_stores_limit_is_refused(site, db, tmp_path, monkeypatch):
    monkeypatch.setattr(files_module, "MAX_FILE_BYTES", 10)
    site.answers = {ZIP: (200, {"content-length": "11"}, b"x" * 11)}
    with pytest.raises(TooBig):
        await site.web(db).file(GOBILDA, ZIP, tmp_path / "download")

    async def endless():
        yield b"x" * 6
        yield b"x" * 6
    site.answers = {ZIP: (200, {}, endless())}   # it doesn't say how long it is
    with pytest.raises(TooBig):
        await site.web(db).file(GOBILDA, ZIP, tmp_path / "again")


async def test_a_full_disk_is_said_before_asking(site, db, tmp_path, monkeypatch):
    def free(bytes_):
        monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=bytes_))

    site.answers = {ZIP: b"x" * 100}
    free(files_module.MIN_FREE_BYTES - 1)
    with pytest.raises(FileRefused) as refused:
        await site.web(db).file(GOBILDA, ZIP, tmp_path / "download")
    assert (refused.value.status, site.asked) == (507, [])
    free(files_module.MIN_FREE_BYTES + 99)   # room to ask, not for this file
    with pytest.raises(FileRefused):
        await site.web(db).file(GOBILDA, ZIP, tmp_path / "download")
    assert len(site.asked) == 1 and not (tmp_path / "download").exists()


async def test_a_download_that_never_ends_is_given_up(site, db, tmp_path, monkeypatch):
    async def slow():
        yield b"PK"
        await asyncio.sleep(30)
    monkeypatch.setattr(vendor_web, "FILE_S", 0.05)
    site.answers = {ZIP: (200, {}, slow())}
    with pytest.raises(NoAnswer):
        await site.web(db).file(GOBILDA, ZIP, tmp_path / "download")
