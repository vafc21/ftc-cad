"""Serves the real app with the fake AI program, to try things by hand without using the plan:

    export FTCCAD_DATA_DIR=/tmp/ftccad
    ftccad-server invite "Test" --role mentor   # prints a code: in the app, Join with a code
    python server/tests/serve_fake.py plate

The settings are those of `ftccad-server serve`, but the address is 127.0.0.1 unless set.
The modes are the functions in fake_cli.py, for example plate, unverified_bad, limit and hang.
GET /usage gives the numbers recorded in fixtures/usage.
"""
import argparse
import os
from pathlib import Path

from fake_cli import MODES, fake_adapters
from ftccad_server import admin
from ftccad_server.admin import run_server
from ftccad_server.config import Settings
from ftccad_server.launch import local_launcher

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=MODES, nargs="?", default="plate")
    mode = parser.parse_args().mode
    settings = Settings.from_env({"FTCCAD_PUBLIC_HOST": "127.0.0.1", **os.environ})
    admin.UPDATE_NOTE = Path(os.environ["FTCCAD_DATA_DIR"]).parent / "switch.json"   # update.py's
    run_server(settings, fake_adapters(mode, settings.mcp_port), local_launcher)
