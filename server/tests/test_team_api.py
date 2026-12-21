"""Rights on every route, the Team routes and `me`, over real sockets (spec 4.2, 5.4, 6.4)."""
import asyncio
import sqlite3
from datetime import UTC, datetime

import pytest

import ftccad_server.app as app_module
from ftccad_server import people
from ftccad_server.people import POSITIONS
from ftccad_server.protocol import MeMsg
from ftccad_server.store import JETSON
from test_api import server, serving  # noqa: F401  (server: the fixture)
from test_join import new_key

NOBODY = {"error": "Nobody like that is on the team."}
OWNER = {"error": "The owner is changed on the Jetson."}
MENTOR = {"error": "The team needs at least one mentor."}


def now():
    return datetime.now(UTC)


def join(server, person_id, code, laptop):
    """A laptop of the person, joined with the code; its key is server.keys[laptop]."""
    key, key_hash = new_key()
    caller = server.store.join(code, laptop, key_hash, None, "127.0.0.1", now())
    server.keys[laptop] = key
    assert caller.person_id == person_id
    return caller.laptop_id


def person(server, name, position="builder", laptop=None):
    """Someone on the team with one laptop (named `laptop`, or "NAME's laptop"), invited on the Jetson."""
    made = server.store.invite(name, "builder" if position == "none" else position, JETSON, now())
    if position == "none":
        server.store.set_position(made.person_id, "none", JETSON)
    join(server, made.person_id, made.code, laptop or f"{name}'s laptop")
    return made.person_id


def another_laptop(server, person_id, laptop):
    return join(server, person_id, server.store.new_laptop_code(person_id, JETSON, now()).code, laptop)


def vlad(server):
    return server.store.caller_for_key(server.keys["desk"]).person_id


def position_of(server, person_id):
    return next(p for p in server.store.team(now()) if p["id"] == person_id)["position"]


def secrets_in_db(server) -> list[str]:
    with sqlite3.connect(server.settings.db_path) as db:
        return ([h for (h,) in db.execute("SELECT key_hash FROM laptops")]
                + [h for (h,) in db.execute("SELECT hash FROM codes")]
                + [h for (h,) in db.execute("SELECT used_key_hash FROM codes WHERE used_key_hash IS NOT NULL")])


# ---- every right of today, straight on the server ----

@pytest.mark.parametrize("position", POSITIONS)
async def test_every_right_of_today_is_checked_for_each_position_straight_on_the_server(tmp_path, position):
    async with serving(tmp_path) as server:
        person(server, "Sam", position)
        other = person(server, "Ana", "builder")
        asks = {
            "keep": ("POST", f"/projects/{server.project}/versions", {"base_version": 1, "source": "x = 1"}),
            "make_project": ("POST", "/projects", {"name": "arm", "kind": "subsystem"}),
            "make_robot": ("POST", "/projects", {"name": "robot", "kind": "robot"}),
            "run_team": ("POST", "/team/invites", {"name": "Lee", "position": "builder"}),
            "change": ("POST", f"/team/people/{other}/position", {"position": "lead"}),
        }
        async with server.http("Sam's laptop") as http:
            for right, (method, path, body) in asks.items():
                answer = await http.request(method, path, json=body)
                need = "run_team" if right == "change" else right
                if people.may(position, need):
                    assert answer.status_code == 200, (right, answer.json())
                else:
                    assert (answer.status_code, answer.json()) == (
                        403, {"error": people.refusal(position, need)}), right
        allowed = people.may(position, "run_team")
        assert position_of(server, other) == ("lead" if allowed else "builder")
        names = {p["name"] for p in server.store.team(now())}
        assert ("Lee" in names) == allowed
        kinds = sorted(p["kind"] for p in server.store.list_projects())
        assert kinds == sorted(["subsystem"] + (["robot"] if people.may(position, "make_robot") else [])
                               + (["subsystem"] if people.may(position, "make_project") else []))


async def test_a_builder_whose_laptop_is_called_ms_rivera_cannot_change_the_team(server):
    rivera = person(server, "Ms. Rivera", "mentor", laptop="Rivera laptop")
    sam = person(server, "Sam", "builder", laptop="Ms. Rivera")
    refused = {"error": people.refusal("builder", "run_team")}
    async with server.http("Ms. Rivera") as http:
        for path, body in ((f"/team/people/{sam}/position", {"position": "mentor"}),
                           (f"/team/people/{rivera}/position", {"position": "none"}),
                           ("/team/invites", {"name": "Lee", "position": "mentor"}),
                           (f"/team/people/{rivera}/remove", {}),
                           (f"/team/people/{rivera}/name", {"name": "Sam"})):
            answer = await http.post(path, json=body)
            assert (answer.status_code, answer.json()) == (403, refused), path
        answer = await http.get("/team/changes")
        assert (answer.status_code, answer.json()) == (403, refused)
        me = (await http.get("/me")).json()
    assert (me["name"], me["position"], me["laptop_name"]) == ("Sam", "builder", "Ms. Rivera")
    assert position_of(server, sam) == "builder" and position_of(server, rivera) == "mentor"


# ---- what the Team screen gets ----

async def test_a_mentor_sees_laptops_ai_and_invites_and_never_a_key_or_a_code(server):
    sam = person(server, "Sam", "builder")
    another_laptop(server, sam, "Sam's desktop")
    server.store.set_ai(sam, True, JETSON)
    waiting = server.store.invite("Ana", "lead", JETSON, now())
    answers = []
    async with server.http() as http:
        made = await http.post("/team/invites", json={"name": "Lee", "position": "builder", "ai": True,
                                                       "is_owner": True})
        assert made.status_code == 200
        assert set(made.json()) == {"code", "name", "position", "expires_at"}
        assert (made.json()["name"], made.json()["position"]) == ("Lee", "builder")
        team = await http.get("/team")
        answers += [team, await http.get("/team/changes"), await http.get("/me")]
        code = await http.post(f"/team/people/{sam}/cancel")   # nothing waiting: fine
        answers.append(code)
    body = team.json()
    assert body["is_mentor"] is True
    rows = {p["name"]: p for p in body["people"]}
    assert list(rows) == ["Vlad", "Sam", "Ana", "Lee"]
    assert [laptop["name"] for laptop in rows["Sam"]["laptops"]] == ["Sam's laptop", "Sam's desktop"]
    assert rows["Sam"]["ai"] is True and rows["Vlad"]["is_owner"] is True
    assert rows["Ana"]["code"]["expires_at"] == waiting.expires_at
    assert rows["Lee"]["code"] is not None and rows["Lee"]["ai"] is False and rows["Lee"]["is_owner"] is False
    text = "".join(answer.text for answer in answers)
    for secret in [*secrets_in_db(server), *server.keys.values(), waiting.code, made.json()["code"]]:
        assert secret not in text
        assert secret.replace("-", "") not in text
    assert "hash" not in text


async def test_everyone_else_sees_only_names_and_positions(server):
    person(server, "Sam", "lead")
    server.store.invite("Ana", "builder", JETSON, now())
    async with server.http("Sam's laptop") as http:
        team = await http.get("/team")
        changes = await http.get("/team/changes")
    assert team.status_code == 200
    assert team.json() == {"is_mentor": False, "people": [
        {"id": vlad(server), "name": "Vlad", "position": "mentor", "is_owner": True},
        {"id": team.json()["people"][1]["id"], "name": "Sam", "position": "lead", "is_owner": False},
        {"id": team.json()["people"][2]["id"], "name": "Ana", "position": "builder", "is_owner": False},
    ]}
    assert (changes.status_code, changes.json()) == (403, {"error": people.refusal("lead", "run_team")})


async def test_a_mentor_cannot_make_a_code_for_the_owner_or_for_someone_whose_ai_is_on(server):
    person(server, "Ms. Rivera", "mentor")
    sam = person(server, "Sam", "builder")
    async with server.http("Ms. Rivera's laptop") as http:
        answer = await http.post(f"/team/people/{vlad(server)}/code")
        assert (answer.status_code, answer.json()) == (403, OWNER)
        assert (await http.post(f"/team/people/{sam}/code")).status_code == 200   # AI off: fine
        server.store.set_ai(sam, True, JETSON)
        answer = await http.post(f"/team/people/{sam}/code")
        assert (answer.status_code, answer.json()) == (
            403, {"error": "Only Sam or the Jetson can make a code for another laptop of Sam."})
        answer = await http.post("/team/people/nobody/code")
        assert (answer.status_code, answer.json()) == (404, NOBODY)
    async with server.http("Sam's laptop") as http:   # Sam's own: fine
        answer = await http.post(f"/team/people/{sam}/code")
        assert answer.status_code == 200 and answer.json()["name"] == "Sam"


async def test_the_ai_can_be_switched_off_in_the_app_and_never_on(server):
    sam = person(server, "Sam", "builder")
    ana = person(server, "Ana", "builder")
    server.store.set_ai(sam, True, JETSON)
    server.store.set_ai(vlad(server), True, JETSON)
    person(server, "Ms. Rivera", "mentor")

    def ai(person_id):
        return next(p for p in server.store.team(now()) if p["id"] == person_id)["ai"]

    async with server.http("Ms. Rivera's laptop") as http:
        answer = await http.post(f"/team/people/{ana}/ai", json={"on": True})
        assert (answer.status_code, answer.json()) == (403, {"error": "Only Vlad can switch the AI on, on the Jetson."})
        assert ai(ana) is False
        answer = await http.post(f"/team/people/{sam}/ai", json={"on": False, "position": "mentor"})
        assert (answer.status_code, answer.json()) == (200, {})
        assert ai(sam) is False and position_of(server, sam) == "builder"
        answer = await http.post(f"/team/people/{vlad(server)}/ai", json={"on": False})
        assert (answer.status_code, answer.json()) == (403, OWNER)
        assert ai(vlad(server)) is True
        answer = await http.post(f"/team/people/{sam}/ai", json={"on": "false"})   # strict: no strings
        assert answer.status_code == 400
    async with server.http("Sam's laptop") as http:   # a builder: not even off
        answer = await http.post(f"/team/people/{ana}/ai", json={"on": True})
        assert (answer.status_code, answer.json()) == (403, {"error": people.refusal("builder", "run_team")})


async def test_the_last_mentor_cannot_remove_themselves_or_change_their_own_position(server):
    rivera = person(server, "Ms. Rivera", "mentor")
    server.store.set_position(vlad(server), "builder", JETSON)   # the Jetson may leave Ms. Rivera alone
    async with server.http("Ms. Rivera's laptop") as http:
        for path, body in ((f"/team/people/{rivera}/position", {"position": "lead"}),
                           (f"/team/people/{rivera}/remove", {})):
            answer = await http.post(path, json=body)
            assert (answer.status_code, answer.json()) == (403, MENTOR), path
        assert (await http.get("/me")).json()["position"] == "mentor"
    assert position_of(server, rivera) == "mentor"


async def test_a_team_change_that_makes_no_sense_says_why(server):
    sam = person(server, "Sam", "builder")
    async with server.http() as http:
        answer = await http.post("/team/invites", json={"name": "sam ", "position": "builder"})
        assert answer.status_code == 400 and answer.json()["error"] == (
            "There is already a sam on the team. Add a last name or an initial.")
        answer = await http.post(f"/team/people/{sam}/position", json={"position": "boss"})
        assert answer.status_code == 400 and answer.json()["error"] == "There is no position called boss."
        answer = await http.post(f"/team/people/{sam}/name", json={"name": "Sam L."})
        assert (answer.status_code, answer.json()) == (200, {})
        answer = await http.post(f"/team/people/{vlad(server)}/name", json={"name": "V"})
        assert (answer.status_code, answer.json()) == (403, OWNER)
        for path in ("/team/people/nobody/remove", "/team/laptops/nothing/remove", "/team/people/nobody/cancel"):
            answer = await http.post(path)
            assert (answer.status_code, answer.json()) == (404, NOBODY), path
    assert {p["name"] for p in server.store.team(now())} == {"Vlad", "Sam L."}


# ---- me, on the connection ----

async def test_me_is_sent_when_the_connection_opens(server):
    sam = person(server, "Sam", "lead")
    async with server.ws("Sam's laptop") as app:
        me = await asyncio.wait_for(app.me.until(lambda m: True), 5)
    assert me == MeMsg(person_id=sam, name="Sam", position="lead", ai=False, is_owner=False, laptop_name="Sam's laptop")
    assert app.got == []   # nothing else was sent


async def test_a_position_change_reaches_an_open_connection_within_30_seconds(server, monkeypatch):
    monkeypatch.setattr(app_module, "KEY_CHECK_S", 0.2)
    sam = person(server, "Sam", "builder")
    async with server.ws("Sam's laptop") as app:
        await asyncio.wait_for(app.me.until(lambda m: True), 5)
        server.store.set_position(sam, "lead", JETSON)
        me = await asyncio.wait_for(app.me.until(lambda m: m.position == "lead"), 5)
        assert (me.name, me.ai) == ("Sam", False)
        server.store.rename(sam, "Sam L.", JETSON)
        await asyncio.wait_for(app.me.until(lambda m: m.name == "Sam L."), 5)
        server.store.set_ai(sam, True, JETSON)
        await asyncio.wait_for(app.me.until(lambda m: m.ai), 5)
        await asyncio.sleep(0.5)   # nothing changes: nothing is sent
        assert len(app.me) == 4


async def test_removing_a_person_gives_their_laptops_401_and_closes_their_connection(server, monkeypatch):
    monkeypatch.setattr(app_module, "KEY_CHECK_S", 0.2)
    sam = person(server, "Sam", "builder")
    another_laptop(server, sam, "Sam's desktop")
    async with server.ws("Sam's laptop") as app:
        await asyncio.wait_for(app.me.until(lambda m: True), 5)
        async with server.http() as http:
            answer = await http.post(f"/team/people/{sam}/remove", json={})
            assert (answer.status_code, answer.json()) == (200, {})
        assert await asyncio.wait_for(app.closed(), 5) == 1008
    for laptop in ("Sam's laptop", "Sam's desktop"):
        async with server.http(laptop) as http:
            answer = await http.get("/health")
            assert (answer.status_code, answer.json()) == (401, {"error": app_module.REMOVED})


async def test_my_laptops_my_code_and_removing_my_own_laptop(server):
    sam = person(server, "Sam", "none")
    desktop = another_laptop(server, sam, "Sam's desktop")
    person(server, "Ana", "builder")
    anas = server.store.caller_for_key(server.keys["Ana's laptop"]).laptop_id
    async with server.http("Sam's laptop") as http:
        me = (await http.get("/me")).json()
        mine = server.store.caller_for_key(server.keys["Sam's laptop"]).laptop_id
        assert {key: me[key] for key in me if key != "laptops"} == {
            "person_id": sam, "name": "Sam", "position": "none", "ai": False, "is_owner": False,
            "laptop_id": mine, "laptop_name": "Sam's laptop", "code_until": None}
        assert [(laptop["id"], laptop["name"]) for laptop in me["laptops"]] == [
            (mine, "Sam's laptop"), (desktop, "Sam's desktop")]
        assert all(set(laptop) == {"id", "name", "seen_at"} for laptop in me["laptops"])
        made = await http.post("/me/code", json={"person_id": vlad(server)})   # always Sam's own
        assert made.status_code == 200
        assert (made.json()["name"], made.json()["position"]) == ("Sam", "none")
        assert (await http.get("/me")).json()["code_until"] == made.json()["expires_at"]
        assert made.json()["code"] not in (await http.get("/me")).text
        assert (await http.post("/me/code/cancel")).json() == {}
        assert (await http.get("/me")).json()["code_until"] is None
        answer = await http.post(f"/me/laptops/{anas}/remove")   # only my own
        assert (answer.status_code, answer.json()) == (404, NOBODY)
        answer = await http.post(f"/me/laptops/{desktop}/remove")
        assert (answer.status_code, answer.json()) == (200, {})
        assert [laptop["name"] for laptop in (await http.get("/me")).json()["laptops"]] == ["Sam's laptop"]
        answer = await http.post(f"/me/laptops/{mine}/remove")   # this one too
        assert (answer.status_code, answer.json()) == (200, {})
        answer = await http.get("/me")
        assert (answer.status_code, answer.json()) == (401, {"error": app_module.REMOVED})
    assert server.store.caller_for_key(server.keys["Ana's laptop"]) is not None
    async with server.http() as http:   # the owner's laptops are changed on the Jetson
        answer = await http.post(f"/me/laptops/{server.laptop_id()}/remove")
        assert (answer.status_code, answer.json()) == (403, OWNER)


async def test_no_route_deletes_anything(server):
    changing = {(method, route.path) for route in server.app.routes
                for method in (getattr(route, "methods", None) or ()) if method in ("DELETE", "PUT", "PATCH")}
    # The one PUT adds a file under its own SHA-256: what is there already has the same bytes (test_files.py).
    assert changing == {("PUT", "/files/{sha256}")}
