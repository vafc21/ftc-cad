"""POST /join over a real socket: the only route that answers without a key (spec 5.3)."""
import hashlib
import json
import logging
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

import ftccad_server.app as app_module
from ftccad_server import people
from ftccad_server.app import MAX_JOIN_BODY, REMOVED
from ftccad_server.config import is_allowed_address
from ftccad_server.store import JETSON, Busy
from test_api import server, serving  # noqa: F401  (server: the fixture)

WRONG = {"error": "This code isn't right. Check it, or ask a mentor for a new one.", "problem": "wrong"}
NOT_VALID = {"error": "The request is not valid."}


def new_key() -> tuple[str, str]:
    key = secrets.token_hex(32)
    return key, hashlib.sha256(key.encode()).hexdigest()


def keyless(server, **options) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(base_url=f"http://{server.host}:{server.settings.public_port}", **options)


def invite(server, name="Sam", position="builder", now=None):
    return server.store.invite(name, position, JETSON, now or datetime.now(UTC))


def wrong_tries(server) -> int:
    with sqlite3.connect(server.settings.db_path) as db:
        return db.execute("SELECT count(*) FROM wrong_codes").fetchone()[0]


def laptops_of(server, person_id) -> list[str]:
    with sqlite3.connect(server.settings.db_path) as db:
        return [name for (name,) in db.execute(
            "SELECT name FROM laptops WHERE person_id=? AND removed_at IS NULL", (person_id,))]


async def test_join_is_the_only_route_that_answers_without_a_key(server):
    body = {"code": "0000-0000-0000", "check": True}
    async with keyless(server) as client:
        answer = await client.post("/join", json=body)
        assert (answer.status_code, answer.json()) == (400, WRONG)
        # A key, even a wrong one, is ignored there.
        answer = await client.post("/join", json=body, headers={"Authorization": "Bearer nope"})
        assert (answer.status_code, answer.json()) == (400, WRONG)
        assert wrong_tries(server) == 2
        huge = b"x" * 3_000_000   # never read: the answer comes first
        for method, path in (("GET", "/join"), ("POST", "/join/"), ("POST", "/join?x=1"), ("PUT", "/join"),
                             ("GET", "/join?code=0000-0000-0000")):
            for content in (json.dumps(body).encode(), huge):
                answer = await client.request(method, path, content=content,
                                              headers={"Content-Type": "application/json"})
                assert answer.status_code == 401, (method, path)
                assert answer.json() == {"error": "This laptop's key is not valid."}
        assert wrong_tries(server) == 2   # none of those reached the route
    async with server.http() as http:   # with a key too: test_join_is_never_reached_through_the_key_gate
        assert (await http.get("/join")).status_code == 401


async def test_a_join_body_over_1_kb_is_refused(server):
    assert MAX_JOIN_BODY == 1024
    too_much = {"error": "That is too much data for one request."}

    async def in_pieces():
        for _ in range(4):
            yield b" " * 300

    async with keyless(server) as client:
        answer = await client.post("/join", content=b" " * 1025, headers={"Content-Type": "application/json"})
        assert (answer.status_code, answer.json()) == (413, too_much)
        answer = await client.post("/join", content=in_pieces(), headers={"Content-Type": "application/json"})
        assert (answer.status_code, answer.json()) == (413, too_much)
        # Exactly 1,024 bytes are read.
        text = json.dumps({"code": "0000-0000-0000", "check": True})
        answer = await client.post("/join", content=text + " " * (1024 - len(text)),
                                   headers={"Content-Type": "application/json"})
        assert (answer.status_code, answer.json()) == (400, WRONG)


async def test_check_says_whose_code_it_is_and_does_not_use_it_up(server):
    made = invite(server, "Sam", "lead")
    async with keyless(server) as client:
        for typed in (made.code, made.code.lower().replace("-", " ")):
            answer = await client.post("/join", json={"code": typed, "check": True})
            assert (answer.status_code, answer.json()) == (200, {"name": "Sam", "position": "lead"})
        _, key_hash = new_key()
        answer = await client.post("/join", json={"code": made.code, "laptop_name": "Sam's laptop",
                                                  "key_hash": key_hash})
        assert answer.status_code == 200
    assert laptops_of(server, made.person_id) == ["Sam's laptop"]


async def test_join_ties_the_sent_hash_to_the_person_and_the_key_works(server):
    made = invite(server, "Sam", "builder")
    key, key_hash = new_key()
    async with keyless(server) as client:
        answer = await client.post("/join", json={"code": made.code, "laptop_name": "Sam's laptop",
                                                  "key_hash": key_hash})
    assert (answer.status_code, answer.json()) == (200, {
        "name": "Sam", "position": "builder", "ai": False, "is_owner": False, "laptop_name": "Sam's laptop"})
    caller = server.store.caller_for_key(key)
    assert (caller.person_id, caller.laptop_name) == (made.person_id, "Sam's laptop")
    async with server.http(key=key) as http:
        assert (await http.get("/health")).json() == {"ok": True}


async def test_a_code_works_once_and_a_second_try_says_already_used(server):
    made = invite(server)
    async with keyless(server) as client:
        _, first = new_key()
        assert (await client.post("/join", json={"code": made.code, "laptop_name": "a", "key_hash": first})
                ).status_code == 200
        _, second = new_key()
        for body in ({"code": made.code, "laptop_name": "b", "key_hash": second}, {"code": made.code, "check": True}):
            answer = await client.post("/join", json=body)
            assert (answer.status_code, answer.json()) == (
                400, {"error": "This code was already used.", "problem": "used"})
    assert laptops_of(server, made.person_id) == ["a"]
    assert wrong_tries(server) == 0   # a code that matches is not a wrong try


async def test_a_join_sent_again_gets_the_same_answer_and_one_laptop(server):
    made = invite(server)
    _, key_hash = new_key()
    body = {"code": made.code, "laptop_name": "Sam's laptop", "key_hash": key_hash}
    async with keyless(server) as client:
        first = await client.post("/join", json=body)
        again = await client.post("/join", json=body)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    assert laptops_of(server, made.person_id) == ["Sam's laptop"]


async def test_a_join_cannot_ask_for_a_position_or_the_ai(server):
    made = invite(server, "Sam", "builder")
    key, key_hash = new_key()
    async with keyless(server) as client:
        answer = await client.post("/join", json={
            "code": made.code, "laptop_name": "x", "key_hash": key_hash,
            "position": "mentor", "ai": True, "is_owner": True, "person_id": "someone"})
    assert answer.status_code == 200
    assert (answer.json()["position"], answer.json()["ai"], answer.json()["is_owner"]) == ("builder", False, False)
    caller = server.store.caller_for_key(key)
    assert (caller.position, caller.ai, caller.is_owner, caller.person_id) == ("builder", False, False, made.person_id)


async def test_five_wrong_codes_make_this_laptop_wait_also_after_a_restart(tmp_path):
    async with serving(tmp_path) as server:
        async with keyless(server) as client:
            for _ in range(people.WRONG_TRIES):
                answer = await client.post("/join", json={"code": "0000-0000-0000", "check": True})
                assert (answer.status_code, answer.json()) == (400, WRONG)
            made = invite(server)   # even a right code waits now
            answer = await client.post("/join", json={"code": made.code, "check": True})
            assert answer.status_code == 429
            waiting = answer.json()
            assert waiting["problem"] == "too_many"
            assert waiting["error"].startswith("Too many wrong codes from this laptop. Try again at ")
            until = datetime.fromisoformat(waiting["at"])
            assert timedelta(minutes=9) < until - datetime.now(UTC) <= people.WRONG_WINDOW
    async with serving(tmp_path, before=server) as again:
        async with keyless(again) as client:
            answer = await client.post("/join", json={"code": made.code, "check": True})
            assert (answer.status_code, answer.json()) == (429, waiting)
            _, key_hash = new_key()
            answer = await client.post("/join", json={"code": made.code, "laptop_name": "x", "key_hash": key_hash})
            assert (answer.status_code, answer.json()) == (429, waiting)


async def test_a_wrong_code_and_a_ran_out_code_say_their_problem_and_time(server, monkeypatch):
    then = datetime(2026, 12, 19, 10, 42, tzinfo=UTC)
    made = invite(server, now=then - people.CODE_LIFE)
    now = then + timedelta(hours=3)
    monkeypatch.setattr(app_module, "_clock", lambda: now)   # the server's own clock
    ran_out = {"error": f"This code ran out on {people.day_time(then, now.astimezone())}. Ask for a new one.",
               "problem": "ran_out", "at": then.isoformat()}
    async with keyless(server) as client:
        _, key_hash = new_key()
        for body in ({"code": made.code, "check": True}, {"code": made.code, "laptop_name": "x", "key_hash": key_hash},
                     # a time the laptop sends means nothing
                     {"code": made.code, "check": True, "now": (then - timedelta(hours=1)).isoformat()}):
            answer = await client.post("/join", json=body)
            assert (answer.status_code, answer.json()) == (400, ran_out)
        answer = await client.post("/join", json={"code": "ABCD-EFGH-JKMN", "laptop_name": "x", "key_hash": key_hash})
        assert (answer.status_code, answer.json()) == (400, WRONG)
        answer = await client.post("/join", json={"code": "not a code", "check": True})
        assert (answer.status_code, answer.json()) == (400, WRONG)


@pytest.mark.parametrize("body", [
    {}, {"code": 123456789012, "check": True}, {"code": "x" * 41, "check": True}, {"code": "0000-0000-0000"},
    {"code": "0000-0000-0000", "laptop_name": "x" * 61, "key_hash": "a" * 64},
    {"code": "0000-0000-0000", "laptop_name": "x", "key_hash": "A" * 64},
    {"code": "0000-0000-0000", "laptop_name": "x", "key_hash": "a" * 64, "old_key": 5},
    {"code": "0000-0000-0000", "laptop_name": "x", "key_hash": "a" * 64, "old_key": "k" * 201},
    {"code": "0000-0000-0000", "check": "yes"}, ["0000-0000-0000"],
])
async def test_a_join_that_makes_no_sense_says_only_that_it_is_not_valid(server, body):
    async with keyless(server) as client:
        answer = await client.post("/join", json=body)
        assert (answer.status_code, answer.json()) == (400, NOT_VALID)
        answer = await client.post("/join", content=b'{"code": "0000-0000-0000"', headers={"Content-Type": "application/json"})
        assert (answer.status_code, answer.json()) == (400, NOT_VALID)
    assert wrong_tries(server) == 0


async def test_the_code_is_in_no_log_line(server, caplog):
    caplog.set_level(logging.DEBUG, logger="")
    made = invite(server)
    normalized = people.normalize_code(made.code)
    _, key_hash = new_key()
    async with keyless(server) as client:
        bodies = [{"code": made.code, "check": True}, {"code": made.code, "laptop_name": "x", "key_hash": key_hash},
                  {"code": made.code, "laptop_name": "x", "key_hash": "nope"}, {"code": made.code},
                  {"code": made.code, "laptop_name": "y", "key_hash": new_key()[1]}]
        for body in bodies:
            await client.post("/join", json=body)
        await client.post("/join", content=json.dumps({"code": made.code})[:-1],
                          headers={"Content-Type": "application/json"})
    logged = "\n".join(f"{record.getMessage()} {record.args} {record.exc_text}" for record in caplog.records)
    for text in (made.code, normalized, made.code.lower()):
        assert text not in logged
        assert text not in caplog.text


async def test_join_refuses_an_address_outside_tailscale(server):
    assert [is_allowed_address(a) for a in ("100.64.0.7", "fd7a:115c:a1e0::1", "127.0.0.1", "::1")] == [True] * 4
    assert [is_allowed_address(a) for a in ("192.168.1.5", "8.8.8.8", "", "nope", "::ffff:8.8.8.8")] == [False] * 5
    made = invite(server)
    body = json.dumps({"code": made.code, "check": True}).encode()
    for client in (("192.168.1.5", 5000), None):
        sent = []

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/join", "raw_path": b"/join", "query_string": b"", "root_path": "",
                 "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
                 "client": client, "server": ("127.0.0.1", 8787)}
        await server.app(scope, receive, send)
        assert sent[0]["status"] == 403
        assert json.loads(sent[1]["body"]) == {"error": "This address can't join."}
    assert wrong_tries(server) == 0


async def test_a_removed_laptops_key_hears_that_it_was_removed(server, monkeypatch):
    assert REMOVED == "This laptop was removed from the team. Ask a mentor for a new code."
    gone = server.add_laptop("gone")
    server.store.remove_laptop(gone)
    async with server.http(gone) as http:
        answer = await http.get("/health")
        assert (answer.status_code, answer.json()) == (401, {"error": REMOVED})
    async with server.http(key="never-a-key") as http:
        answer = await http.get("/health")
        assert (answer.status_code, answer.json()) == (401, {"error": "This laptop's key is not valid."})

    def busy(*_):
        raise Busy("database is locked")

    monkeypatch.setattr(server.store, "key_was_removed", busy)   # a busy database says nothing about the key
    async with server.http(gone) as http:
        answer = await http.get("/health")
        assert (answer.status_code, answer.json()) == (503, {"error": "The server is busy. Try again in a moment."})


async def test_a_request_with_a_key_is_seen_at_most_once_a_minute(server, monkeypatch):
    seen = []
    monkeypatch.setattr(server.store, "seen", lambda laptop_id, now: seen.append((laptop_id, now)))
    times = iter([1000.0, 1010.0, 1059.0, 1061.0])
    monkeypatch.setattr(app_module, "_monotonic", lambda: next(times))
    async with server.http() as http:
        for _ in range(4):
            assert (await http.get("/health")).status_code == 200
    assert [laptop for laptop, _ in seen] == [server.laptop_id(), server.laptop_id()]
    assert all(now.tzinfo is not None for _, now in seen)


async def test_a_forwarded_for_header_changes_nothing_about_the_address(server):
    """Only the TCP peer counts: uvicorn must not take X-Forwarded-For, even from loopback."""
    async with keyless(server, headers={"X-Forwarded-For": "100.64.0.9"}) as client:
        for _ in range(people.WRONG_TRIES):
            answer = await client.post("/join", json={"code": "0000-0000-0000", "check": True})
            assert (answer.status_code, answer.json()) == (400, WRONG)
        answer = await client.post("/join", json={"code": "0000-0000-0000", "check": True})
        assert (answer.status_code, answer.json()["problem"]) == (429, "too_many")
    async with keyless(server, headers={"X-Forwarded-For": "8.8.8.8"}) as client:   # not a reason for a 403
        assert (await client.post("/join", json={"code": "0000-0000-0000", "check": True})).status_code == 429
    with sqlite3.connect(server.settings.db_path) as db:
        assert db.execute("SELECT DISTINCT address FROM wrong_codes").fetchall() == [("127.0.0.1",)]


async def test_join_is_never_reached_through_the_key_gate(server):
    """Only the keyless form, POST /join with nothing after it, reaches the route; with a key, every other form is 401."""
    made = invite(server)
    body = {"code": made.code, "check": True}
    async with server.http() as http:
        for method, path in (("POST", "/join?x=1"), ("GET", "/join"), ("PUT", "/join"),
                             ("DELETE", "/join"), ("GET", "/join?code=" + made.code), ("POST", "/join/")):
            answer = await http.request(method, path, json=body)
            assert (answer.status_code, answer.json()) == (401, {"error": "This laptop's key is not valid."}), (method, path)
        answer = await http.post("/join", json=body)   # the keyless form still works, the key ignored
        assert (answer.status_code, answer.json()) == (200, {"name": "Sam", "position": "builder"})
    assert wrong_tries(server) == 0
