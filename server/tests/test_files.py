"""The file store on the Jetson: PUT, GET and HEAD /files/{sha256}, over real sockets (import spec section 6,
saving design section 7)."""
import asyncio
import errno
import gzip
import hashlib
import json
import shutil
from types import SimpleNamespace

import pytest

from ftccad_server import files as files_module
from ftccad_server import people
from ftccad_server.app import MAX_BODY, TOO_MUCH
from test_api import serving
from test_team_api import person

DAMAGED = {"error": "The file was damaged on the way. Try again."}
NOT_A_HASH = {"error": "That is not a file's SHA-256."}
TOO_BIG = {"error": "This file is over 500 MB, the largest the server takes."}
FULL = {"error": "The server is almost full, so it can't take new files. Ask Vlad to make room."}
NO_LENGTH = {"error": "Send the file's length."}
NOT_VALID_KEY = {"error": "This laptop's key is not valid."}

# Like a STEP file: plain text that repeats a lot. Over the 2 MB of other requests, so the file route's own
# limit is tested by every upload.
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n" + b"".join(
    b"#%d=CARTESIAN_POINT('',(%d.,%d.,0.));\n" % (n, n % 977, n % 613) for n in range(1, 70_000))
SHA = hashlib.sha256(STEP).hexdigest()


@pytest.fixture
async def api(tmp_path):
    """The server with Vlad's laptop ("desk"), a Mechanical lead's ("lead"), a builder's ("builder") and one with no
    position ("none"). Only a robot's Keep sends files, so only those who may change a robot send them."""
    async with serving(tmp_path) as server:
        person(server, "Lea", "lead", laptop="lead")
        person(server, "Ben", "builder", laptop="builder")
        person(server, "Noa", "none", laptop="none")
        yield server


def stored(api) -> list[str]:
    """Every name in the file folder, hidden ones (parts) too."""
    return sorted(path.name for path in api.settings.files_dir.iterdir())


async def put(api, data=STEP, sha=SHA, laptop="lead"):
    async with api.http(laptop) as http:
        return await http.put(f"/files/{sha}", content=data)


async def asgi_put(api, sha, length, messages, laptop="lead"):
    """PUT /files/<sha> handed straight to the app, as uvicorn hands it over: the body as these ASGI messages.
    Returns the answer's status and JSON, and how many messages the app read."""
    taken, sent = [], []

    async def receive():
        assert len(taken) < len(messages), "the app read more than was sent"
        taken.append(messages[len(taken)])
        return taken[-1]

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT", "scheme": "http",
             "path": f"/files/{sha}", "raw_path": f"/files/{sha}".encode(), "root_path": "", "query_string": b"",
             "headers": [(b"authorization", f"Bearer {api.keys[laptop]}".encode()),
                         (b"content-length", str(length).encode())],
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", api.settings.public_port)}
    await api.app(scope, receive, send)
    body = b"".join(message.get("body", b"") for message in sent[1:])
    return sent[0]["status"], json.loads(body), len(taken)


def chunk(data, more=True):
    return {"type": "http.request", "body": data, "more_body": more}


async def raw(api, head: str) -> tuple[int, dict]:
    """Sends only `head` (no body) on a plain socket; the answer must come and the server must close the
    connection, so it never waits for a body it refused."""
    reader, writer = await asyncio.open_connection("127.0.0.1", api.settings.public_port)
    try:
        writer.write(head.encode("latin-1"))
        await writer.drain()
        answer = await asyncio.wait_for(reader.read(), 10)   # until the server closes
    finally:
        writer.close()
    status_line, _, body = answer.partition(b"\r\n\r\n")
    return int(status_line.split()[1]), json.loads(body)


def free_space(monkeypatch, free):
    asked = []

    def disk_usage(path):
        asked.append(path)
        return SimpleNamespace(total=10**13, used=10**13 - free, free=free)

    monkeypatch.setattr(shutil, "disk_usage", disk_usage)
    return asked


async def test_upload_then_download_gives_the_same_bytes(api):
    assert len(STEP) > MAX_BODY
    answer = await put(api)
    assert (answer.status_code, answer.json()) == (200, {"sha256": SHA, "size": len(STEP)})
    assert stored(api) == [f"{SHA}.gz"]
    kept = (api.settings.files_dir / f"{SHA}.gz").read_bytes()
    assert gzip.decompress(kept) == STEP
    assert len(kept) < len(STEP) / 4   # compressed: STEP text shrinks a lot
    async with api.http("desk") as http:
        head = await http.head(f"/files/{SHA}")
        assert head.status_code == 200
        assert head.headers["content-length"] == str(len(STEP))
        got = await http.get(f"/files/{SHA}")
        assert got.status_code == 200
        assert got.content == STEP
        assert got.headers["content-length"] == str(len(STEP))
        assert got.headers["content-type"] == "application/octet-stream"
        other = hashlib.sha256(b"other").hexdigest()
        assert (await http.head(f"/files/{other}")).status_code == 404
        missing = await http.get(f"/files/{other}")
        assert (missing.status_code, missing.json()) == (404, {"error": "There is nothing at this address."})


async def test_a_wrong_hash_is_damaged_and_keeps_nothing(api):
    answer = await put(api, sha=hashlib.sha256(b"another file").hexdigest())
    assert (answer.status_code, answer.json()) == (400, DAMAGED)
    assert stored(api) == []


async def test_only_leads_and_mentors_upload_but_everyone_downloads(api):
    for laptop in ("none", "builder"):
        answer = await put(api, laptop=laptop)
        assert (answer.status_code, answer.json()) == (403, {"error": people.refusal(laptop, "change_robot")})
    assert stored(api) == []
    assert (await put(api, laptop="lead")).status_code == 200
    for laptop in ("none", "builder"):
        async with api.http(laptop) as http:
            assert (await http.head(f"/files/{SHA}")).status_code == 200
            got = await http.get(f"/files/{SHA}")
            assert (got.status_code, got.content) == (200, STEP)


async def test_upload_without_key_gets_401(api):
    assert (await put(api)).status_code == 200   # a file that is there: the key still comes first
    async with api.http(key="nope") as http:
        answer = await http.put(f"/files/{SHA}", content=STEP)
        assert (answer.status_code, answer.json()) == (401, NOT_VALID_KEY)
        assert (await http.get(f"/files/{SHA}")).status_code == 401
        assert (await http.head(f"/files/{SHA}")).status_code == 401
    assert stored(api) == [f"{SHA}.gz"]


async def test_over_500_mb_is_refused_before_reading(api):
    head = (f"PUT /files/{SHA} HTTP/1.1\r\nHost: jetson\r\nAuthorization: Bearer {api.keys['lead']}\r\n"
            f"Content-Length: {files_module.MAX_FILE_BYTES + 1}\r\n\r\n")
    assert await raw(api, head) == (413, TOO_BIG)
    assert stored(api) == []
    status, answer, read = await asgi_put(api, SHA, files_module.MAX_FILE_BYTES + 1, [])
    assert (status, answer, read) == (413, TOO_BIG, 0)


async def test_an_upload_without_its_length_is_411_before_reading(api):
    head = (f"PUT /files/{SHA} HTTP/1.1\r\nHost: jetson\r\nAuthorization: Bearer {api.keys['lead']}\r\n"
            "Transfer-Encoding: chunked\r\n\r\n")
    assert await raw(api, head) == (411, NO_LENGTH)
    assert stored(api) == []


async def test_a_lying_length_is_stopped_while_reading(api):
    thirty = b"0123456789abcdefghijABCDEFGHIJ"
    sent = [chunk(thirty[:10]), chunk(thirty[10:20]), chunk(thirty[20:], more=False)]
    status, answer, read = await asgi_put(api, hashlib.sha256(thirty).hexdigest(), 10, sent)
    assert (status, answer, read) == (400, DAMAGED, 2)   # stopped at the first byte over: the third never read
    assert stored(api) == []


async def test_below_5gb_free_refuses_before_reading(api, monkeypatch):
    asked = free_space(monkeypatch, files_module.MIN_FREE_BYTES - 1 + len(STEP))
    status, answer, read = await asgi_put(api, SHA, len(STEP), [])
    assert (status, answer, read) == (507, FULL, 0)
    assert stored(api) == []
    assert asked == [api.settings.files_dir]
    free_space(monkeypatch, files_module.MIN_FREE_BYTES + len(STEP))   # exactly 5 GB left after it: taken
    assert (await put(api)).status_code == 200


async def test_full_disk_while_writing_keeps_nothing(api, monkeypatch):
    def full(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gzip.GzipFile, "write", full)
    answer = await put(api)
    assert (answer.status_code, answer.json()) == (507, FULL)
    assert stored(api) == []


async def test_upload_cut_off_leaves_nothing_and_a_retry_stores_it(api):
    half = len(STEP) // 2   # more than the store hands to its writer at once: some of it was written
    assert half > files_module.CHUNK
    cut = [chunk(STEP[:half]), {"type": "http.disconnect"}]
    status, _, read = await asgi_put(api, SHA, len(STEP), cut)
    assert read == 2
    assert stored(api) == []
    answer = await put(api)
    assert (answer.status_code, answer.json()) == (200, {"sha256": SHA, "size": len(STEP)})
    assert stored(api) == [f"{SHA}.gz"]


async def test_two_uploads_of_one_file_at_once_store_it_once(api):
    halfway = asyncio.Barrier(2)   # neither upload ends before both have sent half of the file

    async def body():
        yield STEP[:len(STEP) // 2]
        await halfway.wait()
        yield STEP[len(STEP) // 2:]

    async def upload(laptop):
        async with api.http(laptop) as http:
            return await http.put(f"/files/{SHA}", content=body(), headers={"Content-Length": str(len(STEP))})

    answers = await asyncio.gather(upload("lead"), upload("desk"))
    assert [(a.status_code, a.json()) for a in answers] == [(200, {"sha256": SHA, "size": len(STEP)})] * 2
    assert stored(api) == [f"{SHA}.gz"]
    assert gzip.decompress((api.settings.files_dir / f"{SHA}.gz").read_bytes()) == STEP


@pytest.mark.parametrize("bad", ["ABC", "a" * 63, SHA.upper(), "a" * 65, "g" * 64, f"{SHA}%0A", f"{SHA}.gz",
                                 "%2e%2e"])
async def test_bad_hash_strings_are_400(api, bad):
    async with api.http("lead") as http:
        answer = await http.put(f"/files/{bad}", content=b"x")
        assert (answer.status_code, answer.json()) == (400, NOT_A_HASH)
        got = await http.get(f"/files/{bad}")
        assert (got.status_code, got.json()) == (400, NOT_A_HASH)
        assert (await http.head(f"/files/{bad}")).status_code == 400
    assert stored(api) == []
    others = {path.name for path in api.settings.data_dir.iterdir()} - {"files", "parts"}   # parts: the part library's
    assert all(name.startswith("ftccad.db") for name in others), others   # the database and its journal only


def test_a_new_store_deletes_parts_left_from_before(tmp_path):
    """Parts of uploads cut off by a power cut or a crash: when the store starts, no upload can be running."""
    root = tmp_path / "files"
    root.mkdir()
    whole = f"{SHA}.gz"
    (root / whole).write_bytes(gzip.compress(STEP))
    for name in (f".{SHA}.4f0e9a1c-0b6e-4c55-9d1e-7c8a2f3b5e61.part", f".{'b' * 64}.x.part"):
        (root / name).write_bytes(b"half a file")
    (root / ".somebody.part").mkdir()   # not a file: not the store's
    store = files_module.FileStore(root)
    assert sorted(path.name for path in root.iterdir()) == [".somebody.part", whole]
    assert store.has(SHA)


async def test_other_routes_keep_the_2_mb_limit(api):
    async with api.http("desk") as http:
        answer = await http.post("/projects", content=b"x" * (MAX_BODY + 1))
    assert (answer.status_code, answer.json()) == (413, {"error": TOO_MUCH})
