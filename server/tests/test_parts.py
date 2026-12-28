"""The part library: its lists, bringing a part's STEP file in, and REV's names by night. The vendors' websites are a
stand-in (test_vendor_web.Site) that writes down every request; nothing here uses the network."""
import asyncio
import hashlib
import shutil
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx2
import pytest

from ftccad_server import files as files_module
from ftccad_server import parts as parts_module
from ftccad_server.files import FileRefused, FileStore
from ftccad_server.parts import PartLibrary, PartRefused
from ftccad_server.vendors import GOBILDA, REV
from test_part_files import OTHER, STEP, zipped
from test_vendor_web import Site
from test_vendors import CHANNEL, page

G, R = "https://www.gobilda.com", "https://www.revrobotics.com"
LISTS = [f"{site}/xmlsitemap.php{rest}" for site in (G, R) for rest in ("", "?type=products&page=1")]
KEY = "gobilda:1120-series-u-channel-11-hole-288mm-length"
ZIP = f"{G}/content/step_files/1120-0011-0288.zip"
HUB, HUB_STEP = f"{R}/rev-31-1595/", f"{R}/content/cad/REV-31-1595.STEP"
SPROCKETS = f"{R}/DUO-25-metal-sprockets/"
CHANNEL_PART = {"key": KEY, "vendor": "gobilda", "name": "1120 Series U-Channel (11 Hole, 288 mm Length)",
                "sku": "1120-0011-0288", "url": CHANNEL,
                "files": [{"name": "1120-0011-0288.step", "file": hashlib.sha256(STEP).hexdigest(), "bytes": len(STEP)}]}


def step(n) -> bytes:
    return STEP + b"%d" % n


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setattr(parts_module, "LEAST_PARTS", {"gobilda": 10, "rev": 10})   # the fixtures are cut short
    site = Site()
    site.now = datetime(2026, 12, 28, 12, 0).timestamp()   # noon where the server is: not the night
    site.answers = {
        LISTS[0]: page("gobilda_index.xml"), LISTS[1]: page("gobilda_products.xml"),
        LISTS[2]: page("rev_index.xml"), LISTS[3]: page("rev_products.xml"),
        CHANNEL: page("gobilda_channel.html"), ZIP: zipped(("1120-0011-0288.step", STEP)),
        HUB: page("rev_control_hub.html"), HUB_STEP: OTHER, SPROCKETS: page("rev_sprockets.html"),
        **{f"{R}/content/cad/REV-41-{n}.STEP": step(n) for n in (1717, 1720, 1721, 1722, 1723)}}
    return site


@pytest.fixture
async def make(tmp_path, site):
    """A library on the same folder each time, as after a restart; `online=False`: without the network."""
    made = []

    def make(online=True):
        store = FileStore(tmp_path / "files")
        made.append(PartLibrary(tmp_path / "parts", store, httpx2.MockTransport(site.answer) if online else None,
                                lambda: site.now, site.sleep))
        return made[-1]

    yield make
    for library in made:
        await library.close()
    assert [path.name for path in (tmp_path / "parts").iterdir() if path.name.endswith(".part")] == []


@pytest.fixture
async def library(make, site):
    """With both lists read, and nothing asked since."""
    library = make()
    await library.keep_up()
    site.asked.clear()
    return library


def urls(site):
    return [url for _, url in site.asked]


async def refusal(awaitable) -> tuple[int, str]:
    with pytest.raises(PartRefused) as refused:
        await awaitable
    return refused.value.status, str(refused.value)


def found(library, q, **options):
    return [part["name"] for part in library.search(q, **options)["results"]]


# ---- search ----

async def test_before_the_first_list_there_is_nothing_to_find(make):
    assert make().search("1120") == {"results": [], "total": 0, "catalogue": [
        {"vendor": "gobilda", "label": "goBILDA", "count": 0, "read_on": None},
        {"vendor": "rev", "label": "REV", "count": 0, "read_on": None}]}


async def test_a_search_answers_with_parts_and_the_state_of_the_lists(library):
    answer = library.search("1120 288mm")
    assert answer["results"] == [{"key": KEY, "vendor": "gobilda", "name": "1120 Series U-Channel 11 Hole 288 mm Length",
                                  "sku": None, "url": CHANNEL, "files": []}]
    assert answer["total"] == 1
    assert [(row["vendor"], row["read_on"]) for row in answer["catalogue"]] == [
        ("gobilda", "2026-12-28"), ("rev", "2026-12-28")]
    assert [row["count"] for row in answer["catalogue"]] == [len(found(library, "gobilda", limit=100)), 23]


async def test_limit_cuts_the_results_not_the_total(library):
    answer = library.search("1120 channel", limit=3)
    assert len(answer["results"]) == 3 and answer["total"] > 20
    assert library.search("hub", vendor="rev")["total"] == 0


async def test_a_pasted_link_finds_its_part(library, site):
    for link in (CHANNEL, "gobilda.com/1120-Series-U-Channel-11-hole-288mm-length?utm_source=" + "x" * 300):
        assert found(library, link) == ["1120 Series U-Channel 11 Hole 288 mm Length"]
    assert found(library, CHANNEL, vendor="rev") == []
    assert found(library, f"{G}/not-in-the-list/") == []
    await library.fetch(text="REV-41-1717")
    assert found(library, f"{R}/content/cad/REV-41-1717.STEP") == ["REV-41-1717"]   # a link to the file


async def test_an_empty_search_lists_what_the_team_has_newest_first(library, site):
    assert library.search("")["total"] == 0
    await library.fetch(key=KEY)
    await library.fetch(text="REV-31-1595")
    assert found(library, "  ") == ["Control Hub", CHANNEL_PART["name"]]
    assert found(library, "", vendor="gobilda") == [CHANNEL_PART["name"]]
    assert found(library, "", limit=1) == ["Control Hub"] and library.search("", limit=1)["total"] == 2


# ---- the lists ----

async def test_the_lists_are_read_at_the_first_start_and_then_weekly(make, site):
    await make().keep_up()
    assert urls(site) == LISTS
    again = make()                       # a restart: what was read is still there
    await again.keep_up()
    assert urls(site) == LISTS and again.search("1120 288")["total"] == 1
    site.now += timedelta(days=6, hours=23).total_seconds()
    await again.keep_up()
    assert urls(site) == LISTS
    site.now += 7200
    await again.keep_up()
    assert urls(site) == LISTS * 2


@pytest.mark.parametrize("answer", [500, 404, b"", page("gobilda_index.xml"),
                                    b"<urlset><url><loc>https://www.gobilda.com/only-one/</loc></url></urlset>"])
async def test_a_failed_or_strangely_small_list_keeps_the_old_one(library, site, answer):
    before = library.search("1120", limit=100)
    site.answers[LISTS[1]] = answer
    site.now += timedelta(days=8).total_seconds()
    await library.keep_up()
    after = library.search("1120", limit=100)
    assert after["results"] == before["results"]
    assert [row["read_on"] for row in after["catalogue"]] == ["2026-12-28", "2027-01-05"]   # REV's did work


async def test_a_first_list_that_is_strangely_small_is_not_taken(make, site, monkeypatch):
    monkeypatch.setattr(parts_module, "LEAST_PARTS", {"gobilda": 1000, "rev": 10})
    library = make()
    await library.keep_up()
    assert [(row["count"], row["read_on"]) for row in library.search("")["catalogue"]] == [(0, None), (23, "2026-12-28")]


async def test_a_list_that_fails_is_asked_for_again_later_and_later(make, site):
    site.answers[LISTS[0]] = 500
    library = make()
    asked = []
    for _ in range(4 * 24):   # four days, looking every hour
        site.asked.clear()
        await library.keep_up()
        asked.append(LISTS[0] in urls(site))
        site.now += 3600
    assert asked[0] and asked[1:4].count(True) >= 1     # soon again
    assert 4 <= asked.count(True) <= 10                 # but not every hour for days


async def test_a_list_can_have_several_pages(make, site):
    second = f"{G}/xmlsitemap.php?type=products&page=2"
    site.answers[LISTS[0]] = page("gobilda_index.xml").replace(
        b"</sitemapindex>", f"<sitemap><loc>{second.replace('&', '&amp;')}</loc></sitemap></sitemapindex>".encode())
    site.answers[second] = b"<urlset><url><loc>https://www.gobilda.com/a-new-wheel/</loc></url></urlset>"
    library = make()
    await library.keep_up()
    assert found(library, "new wheel") == ["A New Wheel"]
    site.answers[second] = 500           # half a list is not a list
    site.answers[LISTS[1]] = page("gobilda_products.xml").replace(b"1120-series", b"9999-series")
    site.now += timedelta(days=8).total_seconds()
    await library.keep_up()
    assert found(library, "9999") == [] and found(library, "new wheel") == ["A New Wheel"]


async def test_without_the_network_nothing_is_asked_and_search_still_works(library, make, site):
    offline = make(online=False)
    site.now += timedelta(days=30).total_seconds()
    await offline.keep_up()
    assert site.asked == [] and offline.search("1120 288")["total"] == 1


# ---- bringing a part in ----

async def test_a_part_comes_from_its_page_and_then_its_file(library, site, tmp_path):
    assert await library.fetch(key=KEY) == CHANNEL_PART
    assert urls(site) == [CHANNEL, ZIP]
    assert b"".join(FileStore(tmp_path / "files").read(CHANNEL_PART["files"][0]["file"])) == STEP
    assert library.search("1120 288")["results"] == [CHANNEL_PART]
    with library.db._open() as db:   # where from, and when
        assert db.execute("SELECT url, substr(at, 1, 10) FROM part_files").fetchall() == [(ZIP, "2026-12-28")]


async def test_a_part_that_is_here_asks_nobody_even_after_a_restart_without_a_network(library, make, site):
    await library.fetch(key=KEY)
    site.asked.clear()
    for again in (library, make(online=False)):
        for how in ({"key": KEY}, {"key": KEY.upper().replace("GOBILDA", "gobilda")}, {"text": CHANNEL},
                    {"text": "112000110288"}):
            assert await again.fetch(**how) == CHANNEL_PART
    assert site.asked == []


async def test_laptops_asking_at_once_cause_one_download(library, site):
    answers = await asyncio.gather(library.fetch(key=KEY), library.fetch(key=KEY), library.fetch(text=CHANNEL),
                                   library.fetch(text="1120-0011-0288"))
    assert urls(site).count(ZIP) == 1 and urls(site).count(CHANNEL) == 1
    assert {answer["files"][0]["file"] for answer in answers} == {CHANNEL_PART["files"][0]["file"]}


async def test_one_laptop_leaving_does_not_stop_the_download_for_the_other(library, site):
    leaving = asyncio.create_task(library.fetch(key=KEY))
    staying = asyncio.create_task(library.fetch(key=KEY))
    await asyncio.sleep(0)
    leaving.cancel()
    assert await staying == CHANNEL_PART


async def test_only_so_many_parts_wait_in_line(library, site, monkeypatch):
    """Downloads go on when the laptop leaves, so without a limit a script could have the whole catalogue brought in."""
    monkeypatch.setattr(parts_module, "MAX_IN_LINE", 2)
    first = [asyncio.create_task(library.fetch(text=text)) for text in (KEY.replace("gobilda:", G + "/"), "REV-31-1595")]
    await asyncio.sleep(0)
    assert await refusal(library.fetch(text="REV-41-1717")) == (
        503, "The server is bringing in other parts. Try again in a minute.")
    assert (await library.fetch(text="REV-31-1595"))["name"] == "Control Hub"   # one of those in line: no new one
    await asyncio.gather(*first)
    assert (await library.fetch(text="REV-41-1717"))["sku"] == "REV-41-1717"


async def test_one_person_has_only_so_many_places_in_line(library, site):
    going = asyncio.Event()

    async def slow(request):
        await going.wait()
        return await real(request)
    real, library._web._http = site.answer, httpx2.AsyncClient(transport=httpx2.MockTransport(slow))
    mine = [asyncio.create_task(library.fetch(text=f"9999-0000-{n:04}", person="Ben")) for n in range(3)]
    await asyncio.sleep(0)
    assert await refusal(library.fetch(text="REV-31-1595", person="Ben")) == (
        503, "The server is already bringing in 3 parts for you. Try again when one of them is here.")
    joined = asyncio.create_task(library.fetch(text="9999-0000-0001", person="Ben"))   # one of those: no new place
    other = asyncio.create_task(library.fetch(text="REV-31-1595", person="Noa"))
    await asyncio.sleep(0)
    assert not joined.done() and not other.done()
    going.set()
    assert (await other)["name"] == "Control Hub"
    await asyncio.gather(*mine, joined, return_exceptions=True)
    assert (await library.fetch(text="REV-41-1717", person="Ben"))["sku"] == "REV-41-1717"   # the places are free again


async def test_a_part_that_goes_from_the_list_while_it_waits_is_no_such_part(library, site):
    asking = asyncio.create_task(library.fetch(key="rev:rev-21-2807"))
    await asyncio.sleep(0)
    library.db.drop("rev:rev-21-2807")
    assert await refusal(asking) == (404, "REV has no such part.")


async def test_an_unknown_number_goes_straight_to_the_file(library, site):
    by_number = await library.fetch(text="1120-0011-0288")
    assert urls(site) == [ZIP]
    assert (by_number["key"], by_number["name"], by_number["sku"], by_number["url"], by_number["files"]) == (
        "gobilda:1120-0011-0288", "1120-0011-0288", "1120-0011-0288", ZIP, CHANNEL_PART["files"])
    assert found(library, "11200011") == ["1120-0011-0288"]
    # Later its page is found: the same part, not downloaded again and not listed twice.
    assert await library.fetch(key=KEY) == CHANNEL_PART
    assert urls(site) == [ZIP, CHANNEL]
    assert library.search("")["results"] == [CHANNEL_PART]
    assert await library.fetch(key="gobilda:1120-0011-0288") == CHANNEL_PART   # the old key still works


async def test_a_rev_page_without_a_link_has_its_file_at_the_usual_address(library, site):
    hub = await library.fetch(text="REV-31-1595")
    assert urls(site) == [HUB, HUB_STEP]
    assert (hub["key"], hub["name"], hub["files"][0]["name"]) == ("rev:rev-31-1595", "Control Hub", "REV-31-1595.STEP")


async def test_the_pages_link_goes_before_the_usual_address(library, site):
    other = f"{G}/content/step_files/1120-0011-0288-v2.zip"
    site.answers[CHANNEL] = page("gobilda_channel.html").replace(b"/1120-0011-0288.zip\"", b"/1120-0011-0288-v2.zip\"")
    site.answers[other] = zipped(("new.step", OTHER))
    assert [file["name"] for file in (await library.fetch(key=KEY))["files"]] == ["new.step"]
    assert urls(site) == [CHANNEL, other]


async def test_a_dead_link_falls_back_to_the_usual_address(library, site):
    site.answers[CHANNEL] = page("gobilda_channel.html").replace(b"/1120-0011-0288.zip\"", b"/gone.zip\"")
    assert await library.fetch(key=KEY) == CHANNEL_PART
    assert urls(site) == [CHANNEL, f"{G}/content/step_files/gone.zip", ZIP]


async def test_a_page_of_a_few_parts_brings_all_their_files(library, site):
    family = await library.fetch(key="rev:DUO-25-metal-sprockets")
    assert [file["name"] for file in family["files"]] == [
        f"REV-41-{n}.STEP" for n in (1717, 1720, 1721, 1722, 1723)]
    site.asked.clear()
    one = await library.fetch(text="REV-41-1721")    # its file is here already
    assert (one["name"], one["files"], site.asked) == ("26 Tooth Metal #25 Sprocket", [family["files"][2]], [])


async def test_a_page_of_many_parts_asks_which_one(library, site, monkeypatch):
    monkeypatch.setattr(parts_module, "MAX_FILES", 4)
    status, sentence = await refusal(library.fetch(key="rev:DUO-25-metal-sprockets"))
    assert (status, sentence) == (400, "This REV page has 5 parts. Search for the one you need, such as REV-41-1717.")
    assert found(library, "26 tooth sprocket") == ["26 Tooth Metal #25 Sprocket"]   # now it can be found
    site.asked.clear()
    assert len((await library.fetch(key="rev:rev-41-1721"))["files"]) == 1
    assert urls(site) == [f"{R}/content/cad/REV-41-1721.STEP"]


async def test_a_link_the_list_does_not_have_yet_works_too(library, site):
    new = f"{G}/a-new-channel/"
    site.answers[new] = page("gobilda_channel.html")
    part = await library.fetch(text=new)
    assert (part["key"], part["url"], part["files"]) == ("gobilda:a-new-channel", new, CHANNEL_PART["files"])


async def test_a_file_the_store_lost_is_fetched_again(library, make, site, tmp_path):
    await library.fetch(key=KEY)
    (tmp_path / "files" / f"{CHANNEL_PART['files'][0]['file']}.gz").unlink()
    again = make()
    assert again.search("")["total"] == 0
    assert await again.fetch(key=KEY) == CHANNEL_PART


async def test_a_lost_file_of_a_part_known_only_by_number_is_fetched_from_where_it_was(library, make, site, tmp_path):
    await library.fetch(text="1120-0011-0288")
    (tmp_path / "files" / f"{CHANNEL_PART['files'][0]['file']}.gz").unlink()
    site.asked.clear()
    assert (await make().fetch(text="1120-0011-0288"))["files"] == CHANNEL_PART["files"]
    assert urls(site) == [ZIP]


# ---- refusals: one plain sentence each, and nothing kept ----

@pytest.mark.parametrize("how", [{"text": "a wheel"}, {"text": "https://www.andymark.com/hub"}, {"key": "andymark:hub"},
                                 {"key": "nothing"}, {"text": f"{G}/search.php?search_query=x"}])
async def test_not_a_part_of_either_vendor(library, site, how):
    assert await refusal(library.fetch(**how)) == (
        400, "That is not a goBILDA or REV part number, or a link to one of their parts.")
    assert site.asked == []


async def test_no_such_part(library, site):
    assert await refusal(library.fetch(key="gobilda:no-such-part")) == (404, "goBILDA has no such part.")
    assert site.asked == []
    assert await refusal(library.fetch(text=f"{G}/no-such-part/")) == (404, "goBILDA has no such part.")
    site.answers[f"{G}/1120-series-u-channel/"] = page("gobilda_moved.html")   # a category, not a part
    assert await refusal(library.fetch(text=f"{G}/1120-series-u-channel/")) == (404, "goBILDA has no such part.")
    assert await refusal(library.fetch(text="REV-99-9999")) == (404, "REV has no STEP file for a part REV-99-9999.")
    count = library.search("")["catalogue"]
    await library.fetch(key=KEY)
    assert found(library, "no such part") == [] and library.search("")["catalogue"] == count   # no trace of them


async def test_a_part_without_a_step_file_is_not_asked_for_again_the_same_day(library, site):
    no_step = (404, "goBILDA has no STEP file for this part.")
    del site.answers[ZIP]
    assert await refusal(library.fetch(key=KEY)) == no_step
    assert urls(site) == [CHANNEL, ZIP]
    assert await refusal(library.fetch(key=KEY)) == no_step
    assert len(site.asked) == 2
    site.answers[ZIP] = zipped(("1120-0011-0288.step", STEP))
    site.now += 86400
    assert await library.fetch(key=KEY) == CHANNEL_PART


async def test_a_vendor_that_does_not_answer(library, make, site):
    silent = (502, "goBILDA did not answer. Try again in a few minutes.")
    site.answers[CHANNEL] = httpx2.ConnectError("no network")
    assert await refusal(library.fetch(key=KEY)) == silent
    site.answers[CHANNEL] = 500
    assert await refusal(library.fetch(key=KEY)) == silent
    assert await refusal(make(online=False).fetch(key=KEY)) == silent


async def test_a_vendor_that_asks_for_quiet(library, site):
    site.answers[CHANNEL] = (429, {"retry-after": "600"})
    waits = (503, "goBILDA asked the server to wait. Try again in 10 minutes.")
    assert await refusal(library.fetch(key=KEY)) == waits
    assert await refusal(library.fetch(key=KEY)) == waits
    assert urls(site) == [CHANNEL]
    site.now += 590
    assert (await refusal(library.fetch(key=KEY)))[1].endswith("Try again in 1 minute.")
    site.answers[CHANNEL] = (429, {"retry-after": "20000"})
    site.now += 60
    assert (await refusal(library.fetch(key=KEY)))[1].endswith("Try again in 6 hours.")


@pytest.mark.parametrize("typed", ["gobilda.com/.git/config", "9999-0000-0001"])
async def test_a_typed_address_that_is_refused_closes_only_itself(library, site, typed):
    """A website's guard answers 403 for an address that looks like an attack, whoever asks. It says nothing of others."""
    address = f"{G}/.git/config/" if "git" in typed else f"{G}/content/step_files/9999-0000-0001.zip"
    site.answers[address] = 403
    refused = (502, "goBILDA refused this address. Check the part number or the link.")
    assert await refusal(library.fetch(text=typed)) == refused
    assert await library.fetch(key=KEY) == CHANNEL_PART
    assert await refusal(library.fetch(text=typed)) == refused and urls(site).count(address) == 1
    site.now += 3600   # after an hour it may be asked for again
    await refusal(library.fetch(text=typed))
    assert urls(site).count(address) == 2


async def test_a_refusal_of_a_known_part_or_a_list_still_gives_the_shop_its_hour(library, site):
    site.answers[CHANNEL] = 403
    waits = (503, "goBILDA asked the server to wait. Try again in 60 minutes.")
    assert await refusal(library.fetch(text=CHANNEL)) == waits        # typed, but a part of the list
    assert await refusal(library.fetch(text="9999-0000-0001")) == waits
    site.answers[LISTS[2]] = 403
    site.now += timedelta(days=8).total_seconds()
    await library.keep_up()
    assert (await refusal(library.fetch(text="REV-31-1595")))[0] == 503


async def test_so_does_a_refusal_of_a_known_parts_usual_address(library, site):
    """The number was typed, but the lists know it."""
    site.answers[HUB_STEP] = 403
    assert await refusal(library.fetch(text="REV-31-1595")) == (
        503, "REV asked the server to wait. Try again in 60 minutes.")


@pytest.mark.parametrize("sent, status, sentence", [
    (b"<html>nothing here</html>", 502, "What goBILDA sent for this part is not a STEP file."),
    (zipped(("bomb.step", STEP + b"\0" * 20_000_000)), 502, "What goBILDA sent for this part is not a STEP file."),
])
async def test_a_file_that_is_no_step(library, site, sent, status, sentence, tmp_path):
    site.answers[ZIP] = sent
    assert await refusal(library.fetch(key=KEY)) == (status, sentence)
    assert library.search("")["total"] == 0 and list((tmp_path / "files").iterdir()) == []


async def test_a_file_that_is_too_big(library, site, monkeypatch, tmp_path):
    monkeypatch.setattr(files_module, "MAX_FILE_BYTES", 100)
    assert await refusal(library.fetch(key=KEY)) == (
        413, "goBILDA's file for this part is over 500 MB, the largest the server takes.")
    assert list((tmp_path / "files").iterdir()) == []


async def test_a_server_that_is_almost_full(library, site, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda path: SimpleNamespace(free=files_module.MIN_FREE_BYTES - 1))
    with pytest.raises(FileRefused) as refused:
        await library.fetch(key=KEY)
    assert (refused.value.status, str(refused.value)) == (507, files_module.FULL)
    assert ZIP not in urls(site)


async def test_a_disk_that_fills_up_meanwhile(library, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(parts_module, "steps_in", full)
    with pytest.raises(FileRefused) as refused:
        await library.fetch(key=KEY)
    assert refused.value.status == 507


async def test_a_download_that_takes_too_long_goes_on_and_is_there_the_next_time(library, site, monkeypatch):
    monkeypatch.setattr(parts_module, "WAIT_S", 0.05)
    go = asyncio.Event()

    async def slow():
        yield zipped(("1120-0011-0288.step", STEP))[:10]
        await go.wait()
        yield zipped(("1120-0011-0288.step", STEP))[10:]
    site.answers[ZIP] = (200, {}, slow())
    assert await refusal(library.fetch(key=KEY)) == (
        504, "goBILDA is slow right now. The server goes on with this part: try again in a minute.")
    go.set()
    monkeypatch.setattr(parts_module, "WAIT_S", 5)
    assert await library.fetch(key=KEY) == CHANNEL_PART
    assert urls(site) == [CHANNEL, ZIP]


# ---- REV's names, by night ----

def night(site, day=28, hour=1, minute=0):
    site.now = datetime(2026, 12, 28, hour, minute).timestamp() + (day - 28) * 86400


async def test_rev_pages_are_read_for_names_only_at_night_and_each_once(library, site):
    for hour in (12, 23, 0, 5):
        night(site, hour=hour, day=29)
        await library.keep_up()
    assert site.asked == []
    night(site, day=30)
    for _ in range(60):
        await library.keep_up()
        site.now += 60
    read = urls(site)
    assert len(read) == len(set(read)) == 23 and all(url.startswith(R) for url in read)
    assert found(library, "control hub") == ["Control Hub"]
    assert found(library, "26 tooth sprocket") == ["26 Tooth Metal #25 Sprocket"]
    assert all(later - earlier >= 10 for (earlier, _), (later, _) in zip(site.asked, site.asked[1:]))


async def test_only_so_many_pages_a_night_also_with_restarts(library, make, site, monkeypatch):
    monkeypatch.setattr(parts_module, "PAGES_A_NIGHT", 10)
    counts = []
    for day in (29, 30, 31, 32):
        site.asked.clear()
        night(site, day=day)
        for n in range(30):
            if n % 7 == 0:
                library = make()
            await library.keep_up()
            site.now += 60
        counts.append(len(site.asked))
    assert counts == [10, 10, 3, 0]   # 23 pages; one that isn't there is not asked for again either


async def test_a_page_that_did_not_answer_is_tried_another_night(library, site):
    site.answers[HUB] = 500
    for day, times in ((29, 1), (30, 1), (31, 0)):
        site.asked.clear()
        night(site, day=day)
        for _ in range(40):
            await library.keep_up()
            site.now += 60
        assert urls(site).count(HUB) == times
        if day == 29:
            site.answers[HUB] = page("rev_control_hub.html")
    assert found(library, "control hub") == ["Control Hub"]


async def test_a_vendor_that_asks_for_quiet_ends_the_nights_reading(library, site):
    night(site, day=29)
    site.answers = {url: (429, {"retry-after": "14400"}) for url in (HUB, SPROCKETS)} | {
        f"{R}/rev-21-2807/": (429, {"retry-after": "14400"})}
    for _ in range(30):
        await library.keep_up()
        site.now += 60
    assert urls(site) == [f"{R}/rev-21-2807/"]


async def test_a_part_whose_page_was_read_needs_only_its_file(library, site):
    night(site, day=29)
    for _ in range(30):
        await library.keep_up()
        site.now += 60
    site.asked.clear()
    assert (await library.fetch(text="REV-31-1595"))["name"] == "Control Hub"
    assert urls(site) == [HUB_STEP]


async def test_a_part_fetched_by_number_gets_its_name_when_its_page_is_read(library, site):
    assert (await library.fetch(text="REV-41-1721"))["name"] == "REV-41-1721"
    night(site, day=29)
    for _ in range(30):
        await library.keep_up()
        site.now += 60
    part, = library.search("")["results"]
    assert (part["name"], part["url"]) == ("26 Tooth Metal #25 Sprocket", SPROCKETS)


# ---- running by itself ----

async def test_a_mistake_in_the_upkeep_does_not_end_it(library, site, monkeypatch, caplog):
    seen = []

    async def broken(vendor):
        seen.append(vendor)
        raise RuntimeError("a bug")
    monkeypatch.setattr(library, "_keep_up", broken)
    await library.keep_up()
    assert seen == [GOBILDA, REV]
    assert "part library" in caplog.text


async def test_closing_ends_a_download(library, site):
    never = asyncio.Event()

    async def stuck():
        yield b"PK"
        await never.wait()
    site.answers[ZIP] = (200, {}, stuck())
    asking = asyncio.create_task(library.fetch(key=KEY))
    while ZIP not in urls(site):
        await asyncio.sleep(0)
    await asyncio.wait_for(library.close(), 5)
    assert await refusal(asking) == (503, "The server is restarting. Try again in a minute.")


# ---- large and awkward input ----

COMMENTS = b"<!-- a -->" * 40 + b"<div>Sorry, this page was not found</div>"   # 441 bytes that once stopped the server


@pytest.mark.timeout(5)
@pytest.mark.parametrize("page, is_one", [
    (COMMENTS, False), (b"<!--" * 500, False), (b"<!-- a -->" * 400, False), (b" " * 5000 + b"<html>", False),
    (b"<!-- a -->\n" * 40 + b"<!DOCTYPE html>", True), (b"\r\n <HTML lang=en>", True), (b"<!-- <html> -->", False),
    (b"", False)])
def test_whether_it_is_a_web_page_is_told_in_time(tmp_path, page, is_one):
    (tmp_path / "download").write_bytes(page)
    assert parts_module._is_web_page(tmp_path / "download") is is_one


async def test_pages_and_lists_are_never_read_on_the_event_loop(make, site, monkeypatch):
    readers = {}

    def watched(name):
        real = getattr(parts_module, name)

        def read(*args):
            readers.setdefault(name, set()).add(threading.current_thread() is threading.main_thread())
            return real(*args)
        monkeypatch.setattr(parts_module, name, read)
    for name in ("read_sitemap", "listed", "read_page", "steps_in"):
        watched(name)
    library = make()
    await library.keep_up()
    await library.fetch(key=KEY)
    assert readers == {name: {False} for name in ("read_sitemap", "listed", "read_page", "steps_in")}


async def test_a_list_with_far_too_many_parts_is_not_taken(make, site, monkeypatch, caplog):
    """All parts are in memory, and every search goes through them."""
    monkeypatch.setattr(parts_module, "MAX_PARTS", 20)
    library = make()
    await library.keep_up()
    assert [row["count"] for row in library.search("")["catalogue"]] == [0, 0]
    assert "goBILDA's list has over 20 parts, so it was not taken." in caplog.text


@pytest.mark.timeout(8)
async def test_a_page_with_many_links_is_refused_in_time(library, site):
    """Its links name no part numbers, so none of them can be suggested."""
    site.answers[CHANNEL] = b"<h1 class=productView-title>x</h1>" + b"".join(
        b"<a href=/content/step_files/%d.zip>" % n for n in range(20_000))
    status, sentence = await refusal(library.fetch(key=KEY))
    assert (status, sentence) == (400, "This goBILDA page has 200 parts. Search for the one you need.")
