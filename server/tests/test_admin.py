import logging
import socket
import sys
from pathlib import Path

import pytest

from ftccad_server.admin import LogFormat, main
from ftccad_server.store import Store


@pytest.fixture
def env(tmp_path):
    return {"FTCCAD_DATA_DIR": str(tmp_path / "data")}  # no public host on purpose


def run(args, env, capsys):
    code = main(args, env)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_inviting_an_active_name_with_another_position_is_refused(env, capsys):
    run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    code, out, err = run(["invite", "sam lee", "--role", "mentor"], env, capsys)
    assert code == 1 and out == ""
    assert "already" in err and "Traceback" not in err


def test_remove_laptop_stops_its_key_and_frees_the_name(env, capsys):
    key = Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").add_laptop("desk")
    code, out, _ = run(["remove-laptop", "desk"], env, capsys)
    assert code == 0 and "Removed" in out
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").laptop_for_key(key) is None
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").add_laptop("desk")


def test_removing_an_unknown_laptop_says_so(env, capsys):
    code, out, err = run(["remove-laptop", "ghost"], env, capsys)
    assert code == 1 and "ghost" in err and "Traceback" not in err


def test_missing_data_dir_is_a_plain_message(capsys):
    code, out, err = run(["invite", "Sam", "--role", "builder"], {}, capsys)
    assert code == 1 and "FTCCAD_DATA_DIR" in err and "Traceback" not in err


def test_unusable_data_dir_is_a_plain_message(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    code, out, err = run(["invite", "Sam", "--role", "builder"], {"FTCCAD_DATA_DIR": str(blocker / "sub")}, capsys)
    assert code == 1 and err.strip() and "Traceback" not in err


def test_unknown_command_is_refused(env, capsys):
    with pytest.raises(SystemExit) as stop:
        main(["explode"], env)
    assert stop.value.code == 2


def test_removing_from_a_missing_data_folder_does_not_create_it(tmp_path, capsys):
    data = tmp_path / "data"
    code, out, err = run(["remove-laptop", "desk"], {"FTCCAD_DATA_DIR": str(data)}, capsys)
    assert code == 1 and "desk" in err and "Traceback" not in err
    assert not data.exists()


def test_laptop_names_with_spaces_match_in_the_command_line(env, capsys):
    from ftccad_server.store import NameInUse
    store = Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db")
    store.add_laptop("desk ")
    with pytest.raises(NameInUse):
        store.add_laptop(" desk")
    assert run(["remove-laptop", " desk  "], env, capsys)[0] == 0
    run(["invite", " Sam Lee ", "--role", "builder"], env, capsys)
    assert run(["invite", "Sam Lee"], env, capsys)[1].startswith("Sam Lee is already on the team (builder).\n")


def test_a_locked_database_is_not_called_a_folder_problem(env, tmp_path, capsys, monkeypatch):
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    import sqlite3
    import ftccad_server.admin as admin

    def locked(self, *args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(admin.Store, "invite", locked)
    code, out, err = run(["invite", "Ana", "--role", "builder"], env, capsys)
    assert code == 1 and "locked" in err and "folder" not in err and "Traceback" not in err


def test_a_name_with_broken_characters_still_gives_its_code(env, capsys):
    """What Linux makes of an argument that is not valid UTF-8."""
    code, out, err = run(["invite", "Sam\udcff", "--role", "builder"], env, capsys)
    assert (code, err) == (0, "") and out.startswith("Invite for Sam\ufffd, builder. AI: off.\nCode: ")
    Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").add_laptop("desk\udcff")
    assert run(["remove-laptop", "desk\udcff"], env, capsys)[:2] == (0, "Removed desk\ufffd. Its key no longer works.\n")


def test_serve_needs_the_public_address(env, capsys):
    code, out, err = run(["serve"], env, capsys)
    assert code == 1 and "FTCCAD_PUBLIC_HOST" in err and "Traceback" not in err


def test_serve_with_a_taken_port_is_a_plain_message(env, capsys):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = str(taken.getsockname()[1])
        code, out, err = run(["serve"], {**env, "FTCCAD_PUBLIC_HOST": "127.0.0.1", "FTCCAD_PUBLIC_PORT": port},
                             capsys)
    assert code == 1 and err.startswith(f"Could not open port {port} on 127.0.0.1: ")
    assert len(err.splitlines()) == 1


def test_logged_errors_name_the_place_but_not_the_text():
    def broken():
        raise ExceptionGroup("secret group", [ValueError("secret one"), KeyError("secret two")])

    try:
        broken()
    except ExceptionGroup:
        text = LogFormat("%(message)s").format(logging.LogRecord("x", 40, "f", 1, "It broke", None, sys.exc_info()))
    assert "secret" not in text
    assert text.startswith("It broke\nExceptionGroup at ") and "ValueError" in text and "KeyError" in text
    assert "test_admin.py:" in text


# ---- Task 11: doctor, backup, the real launcher, the layout ----

def test_doctor_runs_the_checks_and_gives_their_exit_code(env, capsys, monkeypatch):
    import ftccad_server.doctor as doctor
    calls = []
    monkeypatch.setattr(doctor, "main", lambda env, live, only, tries: calls.append(live) or 3)
    assert main(["doctor"], env) == 3
    assert main(["doctor", "--live"], env) == 3
    assert calls == [False, True]


def test_serve_starts_the_programs_through_sudo(env, monkeypatch):
    import ftccad_server.admin as admin
    seen = {}
    monkeypatch.setattr(admin, "run_server", lambda settings, adapters, launch, vendors: seen.update(launch=launch))
    assert main(["serve"], {**env, "FTCCAD_PUBLIC_HOST": "127.0.0.1"}) == 0
    assert seen["launch"].__qualname__.startswith("sudo_launcher.")


def test_backup_makes_a_copy_in_the_backup_folder(env, tmp_path, capsys):
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    env = {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}
    code, out, err = run(["backup"], env, capsys)
    copies = list((tmp_path / "copies").glob("ftccad-*.db"))
    assert code == 0 and err == "" and len(copies) == 1
    assert out == f"Saved {copies[0]}.\n"
    assert Store(copies[0]).laptop_for_key("nothing") is None


def test_backup_copies_the_new_step_files_too(env, tmp_path, capsys):
    """Saving design section 11: the database and the new files. A stored file never changes (its name is its
    hash), so one copied before is not copied again."""
    import gzip
    import hashlib
    import stat
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    store = Path(env["FTCCAD_DATA_DIR"]) / "files"
    store.mkdir()

    def stored(data: bytes) -> str:
        name = f"{hashlib.sha256(data).hexdigest()}.gz"
        (store / name).write_bytes(gzip.compress(data, mtime=0))
        return name

    first = stored(b"ISO-10303-21; first robot")
    (store / f".{'a' * 64}.0d3c.part").write_bytes(b"half a file")   # being received: not a file yet
    env = {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}
    copies = tmp_path / "copies" / "files"
    code, out, err = run(["backup"], env, capsys)
    assert code == 0 and err == ""
    assert out.splitlines()[1:] == [f"Copied 1 new file to {copies}."]
    assert sorted(p.name for p in copies.iterdir()) == [first]
    assert (copies / first).read_bytes() == (store / first).read_bytes()
    assert stat.S_IMODE((copies / first).stat().st_mode) == 0o600
    assert stat.S_IMODE(copies.stat().st_mode) == 0o700

    (copies / first).write_bytes(b"left as it is")   # shows that it is not copied again
    second = stored(b"ISO-10303-21; second robot")
    code, out, err = run(["backup"], env, capsys)
    assert code == 0 and out.splitlines()[1:] == [f"Copied 1 new file to {copies}."]
    assert sorted(p.name for p in copies.iterdir()) == sorted([first, second])
    assert (copies / first).read_bytes() == b"left as it is"
    code, out, err = run(["backup"], env, capsys)
    assert code == 0 and len(out.splitlines()) == 1   # nothing new: only the database's line
    assert len(list((tmp_path / "copies").glob("ftccad-*.db"))) == 3


def test_backup_without_files_makes_no_files_folder(env, tmp_path, capsys):
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    code, out, err = run(["backup"], {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}, capsys)
    assert code == 0 and len(out.splitlines()) == 1
    assert not (tmp_path / "copies" / "files").exists()


def test_backup_says_when_the_step_files_could_not_be_copied(env, tmp_path, capsys, monkeypatch):
    import ftccad_server.admin as admin

    def full(root, folder):
        raise OSError(28, "No space left on device")

    run(["invite", "Sam", "--role", "builder"], env, capsys)
    monkeypatch.setattr(admin, "backup_files", full)
    code, out, err = run(["backup"], {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}, capsys)
    assert code == 1 and out.startswith("Saved ")
    assert err == "The database was saved, but the STEP files could not be copied: [Errno 28] No space left on device\n"


def test_backup_without_a_database_makes_nothing(env, tmp_path, capsys):
    code, out, err = run(["backup"], env, capsys)
    assert code == 0 and "nothing" in out.lower()
    assert not (tmp_path / "data").exists() and not (tmp_path / "backups").exists()


def test_a_database_from_a_newer_server_is_a_plain_message(env, capsys):
    import sqlite3
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    with sqlite3.connect(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db") as db:
        db.execute("PRAGMA user_version = 42")
    code, out, err = run(["invite", "Ana", "--role", "builder"], env, capsys)
    assert code == 1 and "newer" in err and "Traceback" not in err


def test_backup_of_a_file_from_an_older_server_is_refused_and_leaves_it(env, tmp_path, capsys):
    import sqlite3
    run(["invite", "Sam", "--role", "builder"], env, capsys)
    db = Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db"
    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA user_version = 0")
    code, out, err = run(["backup"], {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}, capsys)
    assert code == 1 and "start the server" in err.lower() and "Traceback" not in err
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    assert not (tmp_path / "copies").exists()


def test_serve_refuses_an_mcp_port_that_run_cli_does_not_use(env, capsys, monkeypatch):
    import ftccad_server.admin as admin
    monkeypatch.setattr(admin, "run_server", lambda *args: pytest.fail("it must not start"))
    code, out, err = run(["serve"], {**env, "FTCCAD_PUBLIC_HOST": "127.0.0.1", "FTCCAD_MCP_PORT": "9001"}, capsys)
    assert code == 1 and "8788" in err and "FTCCAD_MCP_PORT" in err and "Traceback" not in err


def test_doctor_trial_runs_the_trial_checks(env, capsys, monkeypatch):
    import ftccad_server.doctor as doctor
    import ftccad_server.launch as launch
    seen = {}

    async def run_checks(env, adapters, launch, machine):
        return [doctor.Check("Address", "ok", "Fine.")]

    async def trial_checks(env, adapters, launch, machine):
        seen.update(adapters=sorted(adapters), launch=launch)
        return [doctor.Check("Claude Code helper started", "ok", "A helper started and its tool calls show in the output."),
                doctor.Check("Claude Code helper model", "ok", "Asked for sonnet, the helper still ran on the picked model."),
                doctor.Check("Memory with helpers", "ok",
                             "Two runs of Claude Code with 3 helpers each left at least 2.0 GB free.")]

    async def live_checks(*args, **kwargs):
        pytest.fail("--trial is not --live")

    monkeypatch.setattr(doctor, "run_checks", run_checks)
    monkeypatch.setattr(doctor, "trial_checks", trial_checks)
    monkeypatch.setattr(doctor, "live_checks", live_checks)
    monkeypatch.setattr(launch, "sudo_launcher", lambda: "sudo")
    code, out, err = run(["doctor", "--trial"], env, capsys)
    assert code == 0
    assert seen == {"adapters": ["claude", "codex"], "launch": "sudo"}
    assert "10 minutes" in out
    assert out.endswith("ok    Memory with helpers: Two runs of Claude Code with 3 helpers each left at least 2.0 GB "
                        "free.\n\nAll checks passed.\nHelpers can be switched on for: Claude Code.\n")


def test_doctor_trial_is_not_run_after_a_failure_and_not_with_live(env, capsys, monkeypatch):
    import ftccad_server.doctor as doctor
    import ftccad_server.launch as launch

    async def run_checks(env, adapters, launch, machine):
        return [doctor.Check("Claude login", "fail", "Claude Code is not logged in.")]

    monkeypatch.setattr(doctor, "run_checks", run_checks)
    monkeypatch.setattr(doctor, "trial_checks", lambda *args: pytest.fail("it must not run"))
    monkeypatch.setattr(launch, "sudo_launcher", lambda: "sudo")
    code, out, err = run(["doctor", "--trial"], env, capsys)
    assert code == 1 and "FAIL  Trial checks: Not run: fix the failures above first." in out
    with pytest.raises(SystemExit) as stop:
        main(["doctor", "--live", "--trial"], env)
    assert stop.value.code == 2


# ---- limit: FTC CAD's share of each plan ----

import re
import time
from datetime import UTC, datetime, timedelta

import ftccad_server.admin as admin_module
from ftccad_server.app import _with_shares
from ftccad_server.share import Share, ShareBook
from ftccad_server.usage import Limit

REAL_SERVER_RUNNING = admin_module.server_running
NOW = datetime(2026, 12, 18, 14, 0, tzinfo=UTC)   # a Friday; London is on UTC in December
MON, TUE = "2026-12-21T09:00:00+00:00", "2026-12-22T08:00:00+00:00"
SESSION, SESSION_GPT = "2026-12-18T15:10:00+00:00", "2026-12-18T17:40:00+00:00"


@pytest.fixture(autouse=True)
def london(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    monkeypatch.setattr(admin_module, "_local_now", lambda: NOW.astimezone())
    monkeypatch.setattr(admin_module, "server_running", lambda port=8788: True)
    yield
    monkeypatch.undo()
    time.tzset()


def db(env):
    return Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db")


def fill(store, cli, used, minutes_ago=4):
    """FTC CAD's counts as `used` says: {(window, model, resets_at): count}; the last reading was `minutes_ago`."""
    book, at = ShareBook(), NOW - timedelta(minutes=minutes_ago)
    book.add_reading([Limit(w, m, 10, r) for (w, m, r) in used], at - timedelta(hours=1), False)
    book.add_reading([Limit(w, m, 10 + n, r) for (w, m, r), n in used.items()], at, True)
    store.save_book(cli, {**book.saved(), "counting": False})


def both_plans(env):
    store = db(env)
    fill(store, "claude", {("week", None, MON): 31, ("week", "fable", MON): 40, ("session", None, SESSION): 4})
    fill(store, "codex", {("week", None, TUE): 0, ("session", None, SESSION_GPT): 0})
    return store


TABLE = """\
FTC CAD may use part of each limit of your plans. Only FTC CAD's jobs count.
Checked 4 min ago.

Claude    share 50%
  this week                FTC CAD used 31 of 50   starts again Mon 9:00
  this week, Fable         FTC CAD used 40 of 50   starts again Mon 9:00
  5 hours, until 15:10     FTC CAD used  4 of 50
GPT       share 50%
  this week                FTC CAD used  0 of 50   starts again Tue 8:00
  5 hours, until 17:40     FTC CAD used  0 of 50

Change it:   sudo ftccad-server limit 50           (both plans)
             sudo ftccad-server limit claude 60    (one plan)
"""


def test_limit_shows_the_table_exactly(env, capsys):
    both_plans(env)
    assert run(["limit"], env, capsys) == (0, TABLE, "")


def test_limit_works_with_the_server_stopped_and_says_from_when(env, capsys, monkeypatch):
    both_plans(env)
    monkeypatch.setattr(admin_module, "server_running", lambda port=8788: False)
    code, out, err = run(["limit"], env, capsys)
    assert code == 0 and err == ""
    assert "The server is not running: these counts are from 13:56.\n" in out
    assert "Checked" not in out


def test_a_plan_never_read_and_a_plan_at_share_zero(env, capsys):
    store = db(env)
    store.set_share("codex", 0)
    code, out, _ = run(["limit"], env, capsys)
    assert code == 0
    assert "Claude    share 50%\n  Not read yet.\n" in out
    assert "GPT       share 0%\n  FTC CAD may not use GPT (share set to 0).\n" in out


def test_limit_claude_60_changes_only_claude_and_the_next_job_follows_it(env, capsys):
    store = both_plans(env)
    code, out, err = run(["limit", "claude", "60"], env, capsys)
    assert (code, err) == (0, "")
    assert out == ("Claude: FTC CAD may now use 60% of each limit. "
                   "The next job follows it; a running job is not stopped.\n")
    assert (store.get_share("claude"), store.get_share("codex")) == (60, 50)
    assert Share(store, None, now=lambda: NOW).percent("claude") == 60   # no restart


def test_limit_25_says_which_plan_is_already_over_it(env, capsys):
    store = both_plans(env)
    code, out, _ = run(["limit", "25"], env, capsys)
    assert code == 0
    assert out == ("Claude and GPT: FTC CAD may now use 25% of each limit.\n"
                   "Claude has already used 31 this week, more than 25: no Claude job starts until Mon 9:00.\n")
    assert (store.get_share("claude"), store.get_share("codex")) == (25, 25)


def test_a_count_equal_to_the_share_and_a_session(env, capsys):
    fill(db(env), "claude", {("session", None, SESSION): 30})
    _, out, _ = run(["limit", "claude", "30"], env, capsys)
    assert out.endswith("Claude has already used 30 in the 5 hours until 15:10, all of its 30: "
                        "no Claude job starts until 15:10.\n")


def test_a_models_own_window_stops_only_that_models_jobs(env, capsys):
    """As share.refusal: Fable's week stops Fable jobs; Opus and Sonnet still start."""
    fill(db(env), "claude", {("week", None, MON): 20, ("week", "fable", MON): 40})
    _, out, _ = run(["limit", "claude", "25"], env, capsys)
    assert out.endswith("Claude has already used 40 of Fable this week, more than 25: "
                        "no Fable job starts until Mon 9:00.\n")


def test_a_used_up_window_for_all_models_is_named_before_a_models_own(env, capsys):
    fill(db(env), "claude", {("session", None, SESSION): 30, ("week", "fable", MON): 40})
    _, out, _ = run(["limit", "claude", "25"], env, capsys)
    assert out.endswith("Claude has already used 30 in the 5 hours until 15:10, more than 25: "
                        "no Claude job starts until 15:10.\n")


def test_a_long_row_name_does_not_run_into_the_count(env, capsys):
    fill(db(env), "claude", {("week", None, MON): 31, ("session", "fable", SESSION): 4})
    _, out, _ = run(["limit"], env, capsys)
    assert "  this week                   FTC CAD used 31 of 50   starts again Mon 9:00\n" in out
    assert "  5 hours, until 15:10, Fable FTC CAD used  4 of 50\n" in out


def test_a_window_without_a_name_is_one_of_its_limits(env, capsys):
    fill(db(env), "claude", {("other", None, None): 30})
    _, out, _ = run(["limit"], env, capsys)
    assert "  one of its limits        FTC CAD used 30 of 50\n" in out
    _, out, _ = run(["limit", "claude", "25"], env, capsys)
    assert out.endswith("Claude has already used 30 in one of its limits, more than 25: "
                        "no Claude job starts until the share is raised.\n")


def test_a_window_without_a_reset_time_has_no_starts_again(env, capsys):
    store = db(env)
    fill(store, "claude", {("day", None, None): 12})
    _, out, _ = run(["limit"], env, capsys)
    assert "  today                    FTC CAD used 12 of 50\n" in out
    _, out, _ = run(["limit", "claude", "10"], env, capsys)
    assert out.endswith("Claude has already used 12 today, more than 10: no Claude job starts until the share is raised.\n")


def test_limit_claude_0(env, capsys):
    store = both_plans(env)
    code, out, _ = run(["limit", "claude", "0"], env, capsys)
    assert code == 0 and out == "Claude: FTC CAD may not use Claude now (share set to 0).\n"
    assert store.get_share("claude") == 0
    _, out, _ = run(["limit", "0"], env, capsys)
    assert out == "Claude and GPT: FTC CAD may not use Claude or GPT now (share set to 0).\n"


@pytest.mark.parametrize("args", [["claude", "120"], ["claude", "-1"], ["claude", "5.5"], ["claude"], ["101"], ["-1"],
                                  ["5.5"], ["gpt", "abc"]])
def test_a_bad_share_changes_nothing(env, capsys, args):
    store = both_plans(env)
    code, out, err = run(["limit", *args], env, capsys)
    assert (code, out) == (1, "")
    assert err == "The share is a whole number from 0 to 100. Nothing was changed.\n"
    assert (store.get_share("claude"), store.get_share("codex")) == (50, 50)


def test_an_unknown_plan_changes_nothing(env, capsys):
    store = both_plans(env)
    assert run(["limit", "gemini", "50"], env, capsys) == (
        1, "", "There is no plan called gemini. Use claude or gpt. Nothing was changed.\n")
    assert run(["limit", "gemini"], env, capsys)[2].startswith("There is no plan called gemini.")
    assert (store.get_share("claude"), store.get_share("codex")) == (50, 50)


def test_too_many_arguments_change_nothing(env, capsys):
    store = both_plans(env)
    code, out, err = run(["limit", "claude", "60", "70"], env, capsys)
    assert (code, out) == (1, "") and "Nothing was changed." in err
    assert store.get_share("claude") == 50


def test_codex_means_gpt(env, capsys):
    store = both_plans(env)
    for name in ("codex", "gpt", "GPT"):
        assert run(["limit", name, "70"], env, capsys)[1].startswith("GPT: FTC CAD may now use 70%")
        assert (store.get_share("claude"), store.get_share("codex")) == (50, 70)
        store.set_share("codex", 50)


def test_a_saved_book_that_cannot_be_read_is_said_plainly(env, capsys):
    store = both_plans(env)
    with store._tx() as sql:
        sql.execute("UPDATE share_books SET book='not json' WHERE cli='claude'")
    code, out, err = run(["limit"], env, capsys)
    assert code == 0 and err == ""
    assert "Claude    share 50%\n  FTC CAD's use can't be shown yet" in out
    assert "GPT       share 50%\n  this week" in out


def test_limit_shows_what_the_app_shows(env, capsys):
    store = both_plans(env)
    _, out, _ = run(["limit"], env, capsys)
    shown = [int(n) for n in re.findall(r"FTC CAD used +(\d+) of", out)]
    plans = Share(store, None, now=lambda: NOW).plans()
    rows = [{"cli": cli, "limits": [{"window": c.window, "model": c.model} for c in plans[cli]["counts"]]}
            for cli in ("claude", "codex")]
    served = [limit["ftccad_used"] for row in _with_shares(rows, plans) for limit in row["limits"]]
    assert sorted(shown) == sorted(served) and len(shown) == 5


def test_moment_and_ago_as_the_app_writes_them():
    from ftccad_server.admin import ago, moment
    at = lambda *a: datetime(*a, tzinfo=UTC)
    assert moment(at(2026, 12, 18, 15, 10), NOW) == "15:10"
    assert moment(at(2026, 12, 21, 9), NOW) == "Mon 9:00"
    assert moment(at(2027, 1, 1, 9), NOW) == "1 Jan"
    assert moment(at(2026, 12, 25, 9), at(2026, 12, 18, 10)) == "Fri 25 Dec 9:00"
    assert [ago(s) for s in (5, 240, 3 * 3600, 3 * 86400)] == ["just now", "4 min ago", "3 h ago", "3 days ago"]


def test_server_running_sees_a_listener():
    import socket as sk
    server_running = REAL_SERVER_RUNNING
    with sk.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        assert not server_running(port)
        sock.listen()
        assert server_running(port)


# ---- the owner's commands: people, invites and positions ----

import hashlib
import io
import shutil
import sqlite3

from ftccad_server import people
from ftccad_server.store import JETSON, UPGRADE_3_NOTE
from ftccad_server.words import moment

FRI = datetime(2026, 12, 18, 10, 42, tzinfo=UTC)   # London is on UTC in December
HOST = "100.104.22.23"
CODE = re.compile(r"[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}")
ASK = ("The AI runs on Vlad's Claude and ChatGPT plans. Their rules may not allow other people's requests "
       "(main design, section 3). Switch it on for Sam Lee? [y/N] ")
CHANGE_IT = """\
Change it:  sudo ftccad-server role "NAME" lead
            sudo ftccad-server ai "NAME" on
            sudo ftccad-server rename "NAME" "NEW NAME"
            sudo ftccad-server remove-person "NAME"
            sudo ftccad-server remove-laptop "LAPTOP"
See who changed what:  sudo ftccad-server people --changes
"""


@pytest.fixture
def at(monkeypatch):
    """Sets the Jetson's clock for the commands: at(FRI)."""
    def set_clock(when):
        monkeypatch.setattr(admin_module, "_local_now", lambda: when.astimezone())
    set_clock(FRI)
    return set_clock


def code_in(out):
    found = CODE.findall(out)
    assert len(found) == 1, out
    return found[0]


def join(store, code, laptop, n, now=FRI):
    key_hash = hashlib.sha256(f"key {n}".encode()).hexdigest()
    store.join(code, laptop, key_hash, None, "100.64.0.1", now)
    return f"key {n}"


def with_vlad(env):
    """A Jetson whose owner is Vlad (a mentor, AI off), with one laptop."""
    store = db(env)
    store.add_laptop("Vlad's laptop")
    return store


def test_names_with_escapes_or_zero_width_characters_never_reach_people(env, capsys, at):
    """A laptop that joins can't move the cursor, retitle or hide rows in the Jetson's terminal."""
    store = with_vlad(env)
    _, out, _ = run(["invite", "Ana\u200d Cruz\x1b]0;owned\x07", "--role", "builder"], {**env, "FTCCAD_PUBLIC_HOST": HOST},
                    capsys)
    join(store, code_in(out), "desk\x1b[2J\x1b[H\nVlad's laptop\u202e", 1)
    rivera = store.invite("Ms. Rivera", "mentor", JETSON, FRI)
    store.join(rivera.code, "x", hashlib.sha256(b"key 2").hexdigest(), None, "100.64.0.1", FRI)
    by = store.caller_for_key("key 2")
    store.invite("Sam\x1b[8m Lee\u2066", "builder", by, FRI)
    code, out, err = run(["people"], env, capsys)
    assert (code, err) == (0, "")
    assert all(ch.isprintable() or ch == "\n" for ch in out), repr(out)
    assert "Ana Cruz]0;owned" in out and "desk[2J[H Vlad's laptop" in out and "Sam[8m Lee" in out
    assert len(out.splitlines()) == 13   # the owner, a blank, 4 people, a blank, 6 lines of help: nothing more
    _, changes, _ = run(["people", "--changes"], env, capsys)
    assert all(ch.isprintable() or ch == "\n" for ch in changes), repr(changes)


def test_invite_prints_the_code_once_and_the_address(env, capsys, at):
    store = with_vlad(env)
    code, out, err = run(["invite", "Ms. Rivera", "--role", "mentor"], {**env, "FTCCAD_PUBLIC_HOST": HOST}, capsys)
    assert (code, err) == (0, "")
    typed = code_in(out)
    assert out == (f"Invite for Ms. Rivera, mentor. AI: off.\n"
                   f"Code: {typed}\n"
                   f"It works once, until Saturday 10:42.\n"
                   f"In the app: Join with a code. Server address: {HOST}\n")
    with store._tx(write=False) as sql:
        hashes = [row[0] for row in sql.execute("SELECT hash FROM codes")]
    assert hashes == [people.code_hash(people.normalize_code(typed))]
    raw = b"".join(path.read_bytes() for path in Path(env["FTCCAD_DATA_DIR"]).glob("ftccad.db*"))
    assert typed.encode() not in raw and typed.replace("-", "").encode() not in raw
    assert store.check_code(typed, "100.64.0.1", FRI) == ("Ms. Rivera", "mentor")
    _, out, _ = run(["invite", "Ana Cruz", "--role", "mechanical lead"], env, capsys)
    assert out.splitlines()[0] == "Invite for Ana Cruz, mechanical lead. AI: off."
    assert out.splitlines()[3] == ("In the app: Join with a code. "
                                   "Server address: the Jetson's Tailscale address (tailscale ip -4)")


def test_invite_for_someone_on_the_team_makes_a_code_for_their_next_laptop(env, capsys, at):
    store = with_vlad(env)
    _, out, _ = run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    join(store, code_in(out), "Sam's laptop", 1)
    at(FRI + timedelta(minutes=3))
    code, out, err = run(["invite", "sam lee"], env, capsys)
    assert (code, err) == (0, "")
    typed = code_in(out)
    assert out == ("Sam Lee is already on the team (builder).\n"
                   f"Code for Sam Lee's next laptop: {typed}, until Saturday 10:45.\n")
    code, again, _ = run(["invite", "Sam Lee", "--role", "Builder"], env, capsys)   # the same position is fine
    assert code == 0 and again.startswith("Sam Lee is already on the team (builder).\n")
    assert store.check_code(code_in(again), "100.64.0.1", FRI) == ("Sam Lee", "builder")
    with pytest.raises(Exception, match="cancelled"):   # a new code replaces the older one
        store.check_code(typed, "100.64.0.1", FRI)


def test_invite_refuses_a_different_role_and_a_new_person_without_one(env, capsys, at):
    store = with_vlad(env)
    run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    before = (store.team(FRI), store.changes())
    assert run(["invite", "Sam Lee", "--role", "mechanical-lead"], env, capsys) == (
        1, "", 'Sam Lee is already a builder. To change it: sudo ftccad-server role "Sam Lee" lead\n')
    assert run(["invite", "Ana"], env, capsys) == (
        1, "", 'Ana is not on the team yet. Give a position: sudo ftccad-server invite "Ana" --role builder\n')
    assert run(["invite", "Ana", "--role", "none"], env, capsys) == (
        1, "", "Invite someone as a Builder, a Mechanical lead or a Mentor.\n")
    assert run(["invite", "  "], env, capsys) == (1, "", "Type a name.\n")
    assert run(["invite", "x" * 41, "--role", "builder"], env, capsys) == (1, "", "Use at most 40 characters for a name.\n")
    code, out, err = run(["invite", "Ana", "--role", "captain"], env, capsys)
    assert (code, out) == (1, "") and err.startswith("There is no position called captain.")
    assert (store.team(FRI), store.changes()) == before


def test_the_first_mentor_invited_on_an_empty_jetson_is_the_owner(env, capsys, at):
    assert run(["people"], env, capsys) == (0, 'Nobody is on the team yet. Make the first mentor, who becomes the '
                                               'owner: sudo ftccad-server invite "NAME" --role mentor\n', "")
    _, out, _ = run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    assert len(out.splitlines()) == 4   # a builder is not the owner
    code, out, err = run(["invite", "Ms. Rivera", "--role", "mentor"], env, capsys)
    assert (code, err) == (0, "")
    assert out.splitlines()[4:] == ['Ms. Rivera is the owner: the AI runs on their Claude and ChatGPT plans. '
                                     'Switch it on with: sudo ftccad-server ai "Ms. Rivera" on']
    assert run(["people"], env, capsys)[1].startswith("Owner: Ms. Rivera\n\n")
    assert db(env).person_named("Ms. Rivera")["ai"] is False
    _, out, _ = run(["invite", "Ana Cruz", "--role", "mentor"], env, capsys)
    assert len(out.splitlines()) == 4   # the second mentor is not


def team_of_four(env, capsys):
    store = with_vlad(env)
    run(["ai", "Vlad", "on"], env, capsys)
    store.add_laptop("Vlad's desktop")
    for name, position, laptop, n in (("Ms. Rivera", "mentor", "Rivera laptop", 1),
                                      ("Sam Lee", "builder", "Sam's laptop", 2),
                                      ("Ana Cruz", "lead", None, 3)):
        _, out, _ = run(["invite", name, "--role", position], env, capsys)
        if laptop:
            join(store, code_in(out), laptop, n)
    return store


def test_people_shows_the_table_exactly(env, capsys, at):
    team_of_four(env, capsys)
    assert run(["people"], env, capsys) == (0, """\
Owner: Vlad

  Vlad         mentor           AI on   Vlad's laptop, Vlad's desktop
  Ms. Rivera   mentor           AI off  Rivera laptop
  Sam Lee      builder          AI off  Sam's laptop
  Ana Cruz     mechanical lead  AI off  invite waiting, until Sat 10:42

""" + CHANGE_IT, "")
    at(FRI + timedelta(days=1, minutes=1))   # Ana's invite ran out
    _, out, _ = run(["people"], env, capsys)
    assert "  Ana Cruz     mechanical lead  AI off  invite ran out\n" in out
    run(["invite", "Bo", "--role", "builder"], env, capsys)
    db(env).cancel_code(db(env).person_named("Bo")["id"], None, FRI + timedelta(days=1, minutes=1))
    _, out, _ = run(["people"], env, capsys)
    assert "  Bo           builder          AI off  no laptop yet\n" in out


def test_people_changes_lists_who_changed_what_newest_first(env, capsys, at):
    store = db(env)
    at(datetime.now(UTC))
    run(["invite", "Ms. Rivera", "--role", "mentor"], env, capsys)
    _, out, _ = run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    join(store, code_in(out), "Sam's laptop", 1, datetime.now(UTC))
    run(["role", "Sam Lee", "lead"], env, capsys)
    run(["rename", "Sam Lee", "Sam L."], env, capsys)
    code, out, err = run(["people", "--changes"], env, capsys)
    assert (code, err) == (0, "")
    now = datetime.now().astimezone()
    assert out.splitlines() == [f"{moment(datetime.fromisoformat(c['at']), now)}  {c['text']}" for c in store.changes()]
    assert [line.split("  ", 1)[1] for line in out.splitlines()] == [
        "Ms. Rivera (on the Jetson) renamed Sam Lee to Sam L.",
        "Ms. Rivera (on the Jetson) made Sam L. a Mechanical lead",
        "Sam L. joined on Sam's laptop",
        "Ms. Rivera (on the Jetson) invited Sam L. as a Builder",
        "The Jetson made Ms. Rivera the owner",
        "The Jetson invited Ms. Rivera as a Mentor",
    ]


def test_role_takes_every_spelling_of_a_position(env, capsys, at):
    store = with_vlad(env)
    run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    for typed, position, said in (("lead", "lead", "a mechanical lead"), ("mentor", "mentor", "a mentor"),
                                  ("mechanical-lead", "lead", "a mechanical lead"), ("Builder", "builder", "a builder"),
                                  ("mechanical lead", "lead", "a mechanical lead"),
                                  (" Mechanical   Lead ", "lead", "a mechanical lead")):
        assert run(["role", "sam lee", typed], env, capsys) == (0, f"Sam Lee is now {said}.\n", "")
        assert store.person_named("Sam Lee")["position"] == position
    assert run(["role", "Sam Lee", "none"], env, capsys) == (0, "Sam Lee has no position now.\n", "")
    assert store.person_named("Sam Lee")["position"] == "none"
    code, out, err = run(["role", "Sam Lee", "captain"], env, capsys)
    assert (code, out) == (1, "") and err.startswith("There is no position called captain.")
    assert run(["role", "Ghost", "lead"], env, capsys) == (1, "", "Nobody called Ghost is on the team.\n")


def test_ai_on_asks_first_and_no_changes_nothing(env, capsys, monkeypatch, at):
    store = with_vlad(env)
    run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    for answer, said in (("n\n", "Nothing was changed.\n"), ("", "\nNothing was changed.\n"),
                         ("\n", "Nothing was changed.\n"), ("yess\n", "Nothing was changed.\n")):
        monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
        assert run(["ai", "Sam Lee", "on"], env, capsys) == (0, ASK + said, "")
        assert store.person_named("Sam Lee")["ai"] is False
    for answer in ("y\n", " YES \n"):
        run(["ai", "Sam Lee", "off"], env, capsys)
        monkeypatch.setattr(sys, "stdin", io.StringIO(answer))
        assert run(["ai", "Sam Lee", "on"], env, capsys) == (0, ASK + "The AI is now on for Sam Lee.\n", "")
        assert store.person_named("Sam Lee")["ai"] is True
    assert run(["ai", "Sam Lee", "off"], env, capsys) == (0, "The AI is now off for Sam Lee.\n", "")
    assert store.person_named("Sam Lee")["ai"] is False
    assert run(["ai", "Ghost", "off"], env, capsys) == (1, "", "Nobody called Ghost is on the team.\n")


def test_ai_on_for_the_owner_asks_nothing(env, capsys, monkeypatch, at):
    store = with_vlad(env)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert run(["ai", "vlad", "on"], env, capsys) == (0, "The AI is now on for Vlad.\n", "")
    assert store.person_named("Vlad")["ai"] is True


def test_rename_remove_person_and_owner(env, capsys, at):
    store = with_vlad(env)
    _, out, _ = run(["invite", "Ms. Rivera", "--role", "mentor"], env, capsys)
    join(store, code_in(out), "Rivera laptop", 1)
    _, out, _ = run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    first = join(store, code_in(out), "Sam's laptop", 2)
    _, out, _ = run(["invite", "Sam Lee"], env, capsys)
    second = join(store, code_in(out), "Sam's desktop", 3)
    assert run(["rename", "sam lee", " Sam L. "], env, capsys) == (0, "Sam Lee is now called Sam L.\n", "")
    assert run(["rename", "Sam L.", "ms. rivera"], env, capsys) == (
        1, "", "There is already a ms. rivera on the team. Add a last name or an initial.\n")
    assert run(["remove-person", "Sam L."], env, capsys) == (
        0, "Removed Sam L. from the team. Their 2 laptops no longer work.\n", "")
    assert store.caller_for_key(first) is None and store.caller_for_key(second) is None
    assert store.person_named("Sam L.") is None
    assert run(["owner", "Ms. Rivera"], env, capsys) == (0, "Ms. Rivera is now the owner.\n", "")
    assert [p["name"] for p in store.team(FRI) if p["is_owner"]] == ["Ms. Rivera"]
    for args in (["rename", "Ghost", "Bo"], ["remove-person", "Ghost"], ["owner", "Ghost"]):
        assert run(args, env, capsys) == (1, "", "Nobody called Ghost is on the team.\n")


def test_the_jetson_can_change_the_owner_and_the_last_mentor(env, capsys, at):
    store = with_vlad(env)
    assert run(["role", "Vlad", "builder"], env, capsys) == (0, "Vlad is now a builder.\n", "")
    assert run(["rename", "Vlad", "Vlad K."], env, capsys) == (0, "Vlad is now called Vlad K.\n", "")
    assert run(["ai", "Vlad K.", "off"], env, capsys)[0] == 0
    assert run(["remove-person", "Vlad K."], env, capsys) == (
        0, "Removed Vlad K. from the team. Their laptop no longer works.\n", "")
    assert store.team(FRI) == []
    _, out, _ = run(["invite", "Ana Cruz", "--role", "mentor"], env, capsys)
    assert out.splitlines()[-1].startswith("Ana Cruz is the owner: ")


def test_add_laptop_prints_the_sentence_about_codes_and_makes_no_key(env, capsys):
    said = 'Laptops now join with a code: sudo ftccad-server invite "NAME" --role builder\n'
    assert run(["add-laptop", "desk"], env, capsys) == (1, "", said)
    assert run(["add-laptop"], env, capsys) == (1, "", said)
    assert not Path(env["FTCCAD_DATA_DIR"]).exists()


def test_the_update_note_is_printed_once_by_the_command_that_upgraded(env, capsys, at):
    data = Path(env["FTCCAD_DATA_DIR"])
    data.mkdir(mode=0o700)
    shutil.copy(Path(__file__).parent / "fixtures" / "db" / "layout-2.db", data / "ftccad.db")
    code, out, err = run(["people"], env, capsys)
    assert (code, err) == (0, "")
    assert out.startswith(UPGRADE_3_NOTE + "\n\nOwner: Vlad\n\n  Vlad")
    assert out.count(UPGRADE_3_NOTE) == 1
    code, out, err = run(["people"], env, capsys)
    assert code == 0 and UPGRADE_3_NOTE not in out and out.startswith("Owner: Vlad\n")


def test_the_update_note_goes_to_the_log_when_serve_upgrades(env, tmp_path, caplog, monkeypatch):
    import ftccad_server.app as app_module
    from ftccad_server.config import Settings
    data = Path(env["FTCCAD_DATA_DIR"])
    data.mkdir(mode=0o700)
    shutil.copy(Path(__file__).parent / "fixtures" / "db" / "layout-2.db", data / "ftccad.db")

    async def serve(app, settings, stop):
        return None

    monkeypatch.setattr(app_module, "serve", serve)
    admin_module.run_server(Settings.from_env({**env, "FTCCAD_PUBLIC_HOST": "127.0.0.1"}), {}, None)
    assert [r.getMessage() for r in caplog.records if r.name == "ftccad_server.admin"] == [UPGRADE_3_NOTE]


def test_the_commands_work_with_the_server_stopped(env, capsys, monkeypatch, at):
    monkeypatch.setattr(admin_module, "server_running", lambda port=8788: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    store = with_vlad(env)
    _, out, _ = run(["invite", "Sam Lee", "--role", "builder"], env, capsys)
    join(store, code_in(out), "Sam's laptop", 1)
    for args in (["people"], ["people", "--changes"], ["invite", "Sam Lee"], ["role", "Sam Lee", "lead"],
                 ["ai", "Sam Lee", "on"], ["ai", "Sam Lee", "off"], ["rename", "Sam Lee", "Sam L."],
                 ["remove-laptop", "Sam's laptop"], ["owner", "Vlad"], ["remove-person", "Sam L."]):
        code, out, err = run(args, env, capsys)
        assert (code, err) == (0, ""), args


# ---- doctor for one program, and update-models ----

@pytest.fixture
def doctor_runs(monkeypatch):
    """doctor without programs: notes which checks ran, for which programs and models."""
    import ftccad_server.doctor as doctor
    ran = []

    def checks(name):
        async def run(env, adapters, launch, *more):
            ran.append((name, sorted(adapters), *[m for m in more if isinstance(m, tuple)]))
            return [doctor.Check(name, "ok", "Fine.")]
        return run

    for name in ("run_checks", "live_checks", "try_checks"):
        monkeypatch.setattr(doctor, name, checks(name))
    return ran


@pytest.mark.parametrize("args, expected", [
    (["--live"], [("run_checks", ["claude", "codex"]), ("live_checks", ["claude", "codex"], ())]),
    (["--only", "claude"], [("run_checks", ["claude"])]),
    (["--live", "--only", "claude", "--try", "opus", "--try", "sonnet"],
     [("run_checks", ["claude"]), ("live_checks", ["claude"], ("opus", "sonnet"))]),
    (["--only", "codex", "--try", "gpt-6.2-sol"], [("run_checks", ["codex"]), ("try_checks", ["codex"], ("gpt-6.2-sol",))]),
])
def test_doctor_checks_only_what_is_asked(env, capsys, doctor_runs, args, expected):
    code, out, err = run(["doctor", *args], env, capsys)
    assert (code, err) == (0, "") and out.endswith("All checks passed.\n")
    assert doctor_runs == expected


@pytest.mark.parametrize("args, said", [
    (["--try", "gpt-9-sol"], "There is no model gpt-9-sol in the list. Use one of: fable, opus, sonnet, haiku, gpt-"),
    (["--only", "claude", "--try", "gpt-6.2-sol"], "There is no model gpt-6.2-sol in the list. Use one of: fable, opus, sonnet, haiku."),
])
def test_doctor_refuses_a_model_that_is_not_in_the_list(env, capsys, doctor_runs, args, said):
    code, out, err = run(["doctor", *args], env, capsys)
    assert (code, out) == (1, "") and err.startswith(said) and doctor_runs == []


def test_update_models_is_named_in_the_help_and_only_runs_as_root(env, capsys):
    """The ftccad-server command of the Jetson hands it to update.py before this program starts."""
    code, out, err = run(["update-models"], env, capsys)
    assert (code, out) == (1, "") and err == "Run it on the Jetson with sudo: sudo ftccad-server update-models\n"
    with pytest.raises(SystemExit):
        main(["--help"], env)
    assert "update-models" in capsys.readouterr().out
