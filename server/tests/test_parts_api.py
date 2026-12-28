"""GET /parts/search and POST /parts/fetch over real sockets, and the library beside the rest of the server: its
upkeep, its backup, and that no test and no server on a desk ever asks the vendors."""
import asyncio
import hashlib
import os
import sqlite3
from datetime import UTC, datetime

import httpx2
import pytest

import ftccad_server.parts as parts_module
import ftccad_server.vendor_web as vendor_web
from ftccad_server import parts_db
from ftccad_server.admin import main
from test_api import serving
from test_part_files import OTHER, STEP
from test_parts import CHANNEL, CHANNEL_PART, HUB, HUB_STEP, KEY, LISTS, ZIP, site   # noqa: F401 (site is a fixture)
from test_team_api import person

KEYS = {"key", "vendor", "name", "sku", "url", "files"}


@pytest.fixture
async def api(tmp_path, site, monkeypatch):   # noqa: F811
    """The server with a builder's laptop and one of someone without a position. The vendors are the stand-in."""
    monkeypatch.setattr(vendor_web, "SPACING_S", 0)
    monkeypatch.setattr(parts_module, "NIGHT", (0, 0))   # this server has the real clock, and tests run at night too
    async with serving(tmp_path, vendors=httpx2.MockTransport(site.answer)) as server:
        person(server, "Ben", "builder", laptop="builder")
        person(server, "Noa", "none", laptop="none")
        while None in [row["read_on"] for row in server.app.state.parts.search("")["catalogue"]]:
            await asyncio.sleep(0.01)   # the upkeep reads both lists by itself
        site.asked.clear()
        yield server


async def search(api, laptop="none", **query):
    async with api.http(laptop) as http:
        return await http.get("/parts/search", params=query)


async def fetch(api, laptop="builder", **body):
    async with api.http(laptop) as http:
        return await http.post("/parts/fetch", json=body)


async def test_everyone_with_a_laptop_may_search(api):
    answer = await search(api, q="1120 288mm")
    assert answer.status_code == 200
    body = answer.json()
    assert set(body) == {"results", "total", "catalogue"} and body["total"] == 1
    assert body["results"][0]["key"] == KEY and set(body["results"][0]) == KEYS
    assert [set(row) for row in body["catalogue"]] == [{"vendor", "label", "count", "read_on"}] * 2
    assert len((await search(api, q="1120", limit=2)).json()["results"]) == 2
    assert (await search(api, q="hub", vendor="rev")).json()["total"] == 0
    assert (await search(api)).json()["results"] == []


@pytest.mark.parametrize("query, field", [({"limit": 0}, "limit"), ({"limit": 101}, "limit"), ({"limit": "x"}, "limit"),
                                          ({"vendor": "andymark"}, "vendor"), ({"q": "x" * 501}, "q")])
async def test_a_search_that_makes_no_sense_is_400(api, query, field):
    answer = await search(api, **query)
    assert (answer.status_code, answer.json()) == (400, {"error": f"The request is not valid: {field}."})


async def test_a_builder_brings_a_part_in_and_every_laptop_gets_its_file(api, site):   # noqa: F811
    answer = await fetch(api, key=KEY)
    assert (answer.status_code, answer.json()) == (200, CHANNEL_PART)
    assert [url for _, url in site.asked] == [CHANNEL, ZIP]
    async with api.http("none") as http:
        got = await http.get(f"/files/{CHANNEL_PART['files'][0]['file']}")
        assert (got.status_code, got.content) == (200, STEP)
    assert (await search(api)).json()["results"] == [CHANNEL_PART]
    assert (await fetch(api, laptop="desk", text="1120-0011-0288")).json() == CHANNEL_PART
    assert len(site.asked) == 2


async def test_two_laptops_at_once_cause_one_download(api, site):   # noqa: F811
    first, second = await asyncio.gather(fetch(api, text="REV-31-1595"), fetch(api, laptop="desk", text=HUB))
    assert first.json() == second.json() and first.json()["files"][0]["file"] == hashlib.sha256(OTHER).hexdigest()
    assert [url for _, url in site.asked] == [HUB, HUB_STEP]


async def test_places_in_line_count_for_each_person_not_each_laptop(api, monkeypatch):
    asked = []

    async def fetch_as(key, text, person):
        asked.append(person)
        return {}
    monkeypatch.setattr(api.app.state.parts, "fetch", fetch_as)
    person(api, "Ada", "mentor", laptop="ada")
    for laptop in ("builder", "ada", "builder"):
        assert (await fetch(api, laptop, text="REV-31-1595")).status_code == 200
    ids = {who["name"]: who["id"] for who in api.store.team(datetime.now(UTC))}
    assert asked == [ids["Ben"], ids["Ada"], ids["Ben"]]


async def test_fetching_needs_the_right_to_keep_a_version(api, site):   # noqa: F811
    answer = await fetch(api, laptop="none", key=KEY)
    assert (answer.status_code, answer.json()) == (
        403, {"error": "Builders and up can bring in parts. Your position: No position yet."})
    assert site.asked == []


@pytest.mark.parametrize("body", [{}, {"key": KEY, "text": CHANNEL}, {"key": 5}, {"text": None}, {"text": "x" * 501}])
async def test_exactly_one_of_key_and_text(api, body):
    answer = await fetch(api, **body)
    assert answer.status_code == 400 and answer.json()["error"].startswith("The request is not valid")


async def test_a_refusal_is_the_servers_usual_error(api):
    answer = await fetch(api, text="a wheel")
    assert (answer.status_code, answer.json()) == (400, {"error": parts_module.NOT_A_PART})
    answer = await fetch(api, key="gobilda:nothing")
    assert (answer.status_code, answer.json()) == (404, {"error": "goBILDA has no such part."})


async def test_a_fetched_part_can_be_placed_on_a_robot(api):
    sha = (await fetch(api, key=KEY)).json()["files"][0]["file"]
    robot = api.store.create_project("robot", "robot")
    item = ('{"robot": 1, "items": [{"id": "4f0e9a1c-0b6e-4c55-9d1e-7c8a2f3b5e61", "kind": "file", "file": "%s", '
            '"name": "Channel", "at": [0, 0, 0], "turn": [0, 0, 0]}]}' % sha)
    async with api.http() as http:
        answer = await http.post(f"/projects/{robot}/versions", json={"base_version": 1, "source": item})
    assert (answer.status_code, answer.json()) == (200, {"n": 2})


async def test_a_slow_vendor_holds_nobody_else_up(api, site):   # noqa: F811
    go = asyncio.Event()

    async def slow():
        await go.wait()
        yield STEP
    site.answers[HUB_STEP] = (200, {}, slow())
    waiting = asyncio.create_task(fetch(api, text="REV-31-1595"))
    while HUB_STEP not in [url for _, url in site.asked]:
        await asyncio.sleep(0.01)
    assert (await asyncio.wait_for(search(api, q="1120"), 2)).status_code == 200
    assert (await asyncio.wait_for(fetch(api, key=KEY), 2)).json() == CHANNEL_PART   # the other vendor
    go.set()
    assert (await waiting).json()["name"] == "Control Hub"


async def test_the_server_stops_while_a_part_is_on_its_way(tmp_path, site, monkeypatch):   # noqa: F811
    monkeypatch.setattr(vendor_web, "SPACING_S", 0)

    async def never():
        await asyncio.Event().wait()
        yield b""
    site.answers[ZIP] = (200, {}, never())
    async with asyncio.timeout(10):
        async with serving(tmp_path, vendors=httpx2.MockTransport(site.answer)) as server:
            waiting = asyncio.create_task(fetch(server, laptop="desk", text=CHANNEL))
            while ZIP not in [url for _, url in site.asked]:
                await asyncio.sleep(0.01)
        answer = await waiting
    assert (answer.status_code, answer.json()) == (503, {"error": "The server is restarting. Try again in a minute."})
    assert list((tmp_path / "data" / "parts").glob(".*")) == []


@pytest.mark.parametrize("how", ["not ours", "locked", "broken inside"])
async def test_without_a_usable_parts_db_everything_else_works(tmp_path, monkeypatch, caplog, how):
    """Not ours: put back from the backup with sudo, so that it is root's."""
    if how == "not ours" and os.geteuid() == 0:
        pytest.skip("root can read everything")
    monkeypatch.setattr(parts_db, "BUSY_S", 0.1)
    path = tmp_path / "data" / "parts" / parts_db.PARTS_DB_NAME
    parts_db.PartsDb(path)
    held = sqlite3.connect(path, isolation_level=None)
    if how == "not ours":
        path.chmod(0)
    elif how == "locked":
        held.execute("BEGIN EXCLUSIVE")
    else:
        held.execute("INSERT INTO parts(key, vendor, url, name, listed, steps) VALUES ('x', 'rev', '', '', 1, '[')")
    async with serving(tmp_path) as server:
        person(server, "Ben", "builder", laptop="builder")
        sentence = {"error": "The part library can't be used right now. Ask Vlad to look at the server's log."}
        for answer in (await search(server, "builder", q="hub"), await fetch(server, text="REV-31-1595")):
            assert (answer.status_code, answer.json()) == (503, sentence)
        async with server.http("builder") as http:
            assert (await http.get("/projects")).status_code == 200
    held.close()
    path.chmod(0o600)
    assert f"The part library is off, because {path} can't be used" in caplog.text
    assert [file.name for file in path.parent.iterdir() if file.name.startswith("parts-unreadable")] == []


async def test_a_server_without_a_way_to_the_vendors_never_asks(tmp_path, monkeypatch):
    """Every other test's server, and serve_fake.py: nothing may go to the real websites by accident."""
    real = httpx2.AsyncHTTPTransport.handle_async_request

    async def only_here(self, request):   # this test's own laptop
        assert request.url.host == "127.0.0.1", "the network was used"
        return await real(self, request)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", only_here)
    async with serving(tmp_path) as server:
        await asyncio.sleep(0.05)
        answer = await fetch(server, laptop="desk", text="REV-31-1595")
        assert (answer.status_code, answer.json()) == (
            502, {"error": "REV did not answer. Try again in a few minutes."})
        assert server.app.state.parts.search("")["catalogue"][0]["read_on"] is None


def test_the_nightly_backup_takes_the_library_along(tmp_path, capsys):
    env = {"FTCCAD_DATA_DIR": str(tmp_path / "data"), "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}

    async def bring():
        async with serving(tmp_path) as server:
            library = server.app.state.parts
            library.db.add("rev", parts_module.Listed("rev:hub", HUB, "Control Hub", "REV-31-1595"))
            library.db.add_files("rev:hub", [parts_module.Kept("hub.STEP", "a" * 64, 5, HUB_STEP)],
                                 "2026-12-28T12:00:00.000+00:00")
    asyncio.run(bring())
    assert main(["backup"], env) == 0
    with sqlite3.connect(tmp_path / "copies" / "parts.db") as copy:
        assert copy.execute("SELECT key, url FROM part_files").fetchall() == [("rev:hub", HUB_STEP)]


def test_a_backup_says_when_the_library_could_not_be_copied(tmp_path, capsys, monkeypatch):
    import ftccad_server.admin as admin

    def broken(path, folder):
        raise sqlite3.DatabaseError("file is not a database")
    env = {"FTCCAD_DATA_DIR": str(tmp_path / "data"), "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}
    main(["people"], env)
    monkeypatch.setattr(admin, "backup_parts", broken)
    capsys.readouterr()
    assert main(["backup"], env) == 1
    out, err = capsys.readouterr()
    assert out.startswith("Saved ")
    assert err == ("The database and the STEP files were saved, but the part library's list could not be copied: "
                   "file is not a database\n")


def test_only_the_installed_server_gets_a_way_to_the_vendors(tmp_path, monkeypatch):
    import ftccad_server.admin as admin
    seen = {}
    monkeypatch.setattr(admin, "run_server", lambda *args, **options: seen.update(options))
    env = {"FTCCAD_DATA_DIR": str(tmp_path / "data"), "FTCCAD_PUBLIC_HOST": "127.0.0.1"}
    assert main(["serve"], env) == 0
    assert isinstance(seen["vendors"], httpx2.AsyncHTTPTransport)
