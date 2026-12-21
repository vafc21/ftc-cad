"""The real FTC CAD server on this computer, for app/src-tauri/tests/transfer.rs: uvicorn on a free port of
127.0.0.1, with its data in DATA, made as server/tests makes it (`serving`). Prints one JSON line, then serves
until its standard input closes.

    python -I -B real_server.py SERVER_SRC SERVER_TESTS DATA MODE

MODE "full": the disk has exactly the 5 GB that the server keeps free, so every new file is refused with 507.
The line: {"url": ..., "keys": {"lead": ..., "builder": ...}, "builder_refusal": ..., "full": ..., "too_big": ...,
"bad_key": ...}. The keys are made for this run only.
"""
import asyncio
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

src, tests, data, mode = sys.argv[1:5]
sys.path[:0] = [src, tests]

from ftccad_server import app as app_module  # noqa: E402
from ftccad_server import files, people  # noqa: E402
from test_api import serving  # noqa: E402
from test_team_api import person  # noqa: E402


async def main():
    if mode == "full":
        shutil.disk_usage = lambda path: SimpleNamespace(
            total=10**13, used=10**13 - files.MIN_FREE_BYTES, free=files.MIN_FREE_BYTES)
    async with serving(Path(data)) as server:
        person(server, "Lea", "lead", laptop="lead")
        person(server, "Ben", "builder", laptop="builder")
        print(json.dumps({
            "url": f"http://127.0.0.1:{server.settings.public_port}",
            "keys": {"lead": server.keys["lead"], "builder": server.keys["builder"]},
            "builder_refusal": people.refusal("builder", "change_robot"),
            "full": files.FULL,
            "too_big": files.TOO_BIG,
            "bad_key": app_module.NOT_VALID_KEY,
        }), flush=True)
        await asyncio.get_running_loop().run_in_executor(None, sys.stdin.read)


asyncio.run(main())
