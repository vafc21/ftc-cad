"""Makes tests/fixtures/db/layout-2.db: a database as today's layout-2 server leaves it, made only
through that server's own Store, so the upgrade to layout 3 is tested on a real file.

    cd server && .venv/bin/python tests/make_layout_2_db.py tests/fixtures/db

It also writes layout-2.keys.json, each laptop's key. They are test keys, for this file only.
"""
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

from ftccad_server import store

LAPTOP, DESKTOP, OLD = "Vlad's laptop", "Vlad's desktop", "old"


def make(path: Path) -> dict[str, str]:
    s = store.Store(path)
    keys = {name: s.add_laptop(name) for name in (LAPTOP, DESKTOP, OLD)}
    laptop, desktop, old = (s.laptop_for_key(keys[name]) for name in (LAPTOP, DESKTOP, OLD))

    claw = s.create_project("claw", "subsystem")
    robot = s.create_project("robot", "robot")

    s.add_job("job-claw-1", claw, laptop)   # finished, kept as version 2
    s.end_job("job-claw-1", "done", None, "Made the claw 2 mm wider.",
              {"source": "print('claw v2')", "summary": "2 mm wider"})
    s.keep_version(claw, 1, "print('claw v2')", laptop, "job-claw-1", dismiss_job=True)
    s.keep_version(claw, 2, "print('claw v3')", desktop, None)
    s.keep_version(robot, 1, "print('robot v2')", old, None)

    s.add_job("job-claw-2", claw, desktop)   # finished, with text and a proposal, not seen yet
    s.end_job("job-claw-2", "done", None, "Rounded the edges.",
              {"source": "print('claw v4')", "summary": "rounded edges"})
    s.add_job("job-robot-1", robot, laptop)   # dismissed
    s.end_job("job-robot-1", "failed", "stopped by hand", "", None)
    s.dismiss_job("job-robot-1", laptop)
    s.save_draft("job-claw-2", claw, "print('claw draft')")
    s.set_session(claw, "claude-opus-5-5", "session-1")

    s.set_share("claude", 40)
    s.save_book("claude", {"windows": [{"window": "5h", "model": "all", "used": 12.5, "last": 12.5,
                                        "resets_at": "2026-12-19T15:00:00+00:00"}],
                           "last_reading": {"at": "2026-12-19T10:00:00+00:00", "idle": False},
                           "reported": None})
    s.remove_laptop(OLD)
    return keys


def main(out_dir: str) -> None:
    if store.LAYOUT != 2:
        sys.exit("Run this with the layout-2 store (commit 00dcd28).")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:   # the Store closes its folder: not the fixtures'
        path = Path(folder) / "data" / "ftccad.db"
        keys = make(path)
        db = sqlite3.connect(path, isolation_level=None)
        try:   # one file, without its WAL beside it
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("PRAGMA journal_mode=DELETE")
            assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        finally:
            db.close()
        (out / "layout-2.db").write_bytes(path.read_bytes())
    (out / "layout-2.keys.json").write_text(json.dumps(keys, indent=2) + "\n")
    print(f"Wrote {out / 'layout-2.db'} and {out / 'layout-2.keys.json'}.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: make_layout_2_db.py OUT_DIR")
    main(sys.argv[1])
