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


def test_add_laptop_prints_the_key_once_and_it_works(env, capsys):
    code, out, err = run(["add-laptop", "desk"], env, capsys)
    assert code == 0 and err == ""
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 2
    assert "won't be shown again" in lines[1]
    key = lines[0].split()[-1]
    assert out.count(key) == 1
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").laptop_for_key(key) is not None


def test_adding_an_active_name_again_is_refused(env, capsys):
    run(["add-laptop", "desk"], env, capsys)
    code, out, err = run(["add-laptop", "desk"], env, capsys)
    assert code == 1 and out == ""
    assert "already" in err and "Traceback" not in err


def test_remove_laptop_stops_its_key_and_frees_the_name(env, capsys):
    _, out, _ = run(["add-laptop", "desk"], env, capsys)
    key = out.splitlines()[0].split()[-1]
    code, out, _ = run(["remove-laptop", "desk"], env, capsys)
    assert code == 0 and "Removed" in out
    assert Store(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db").laptop_for_key(key) is None
    assert run(["add-laptop", "desk"], env, capsys)[0] == 0


def test_removing_an_unknown_laptop_says_so(env, capsys):
    code, out, err = run(["remove-laptop", "ghost"], env, capsys)
    assert code == 1 and "ghost" in err and "Traceback" not in err


def test_missing_data_dir_is_a_plain_message(capsys):
    code, out, err = run(["add-laptop", "desk"], {}, capsys)
    assert code == 1 and "FTCCAD_DATA_DIR" in err and "Traceback" not in err


def test_unusable_data_dir_is_a_plain_message(tmp_path, capsys):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    code, out, err = run(["add-laptop", "desk"], {"FTCCAD_DATA_DIR": str(blocker / "sub")}, capsys)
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
    run(["add-laptop", "desk "], env, capsys)
    assert run(["add-laptop", " desk"], env, capsys)[0] == 1
    assert run(["remove-laptop", " desk  "], env, capsys)[0] == 0


def test_a_locked_database_is_not_called_a_folder_problem(env, tmp_path, capsys, monkeypatch):
    run(["add-laptop", "desk"], env, capsys)
    import sqlite3
    import ftccad_server.admin as admin

    def locked(self, *args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(admin.Store, "add_laptop", locked)
    code, out, err = run(["add-laptop", "other"], env, capsys)
    assert code == 1 and "locked" in err and "folder" not in err and "Traceback" not in err


def test_a_laptop_name_with_broken_characters_still_gives_its_key(env, capsys):
    """What Linux makes of an argument that is not valid UTF-8."""
    code, out, err = run(["add-laptop", "desk\udcff"], env, capsys)
    assert (code, err) == (0, "") and out.startswith("Key for desk\ufffd: ")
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
    monkeypatch.setattr(doctor, "main", lambda env, live: calls.append(live) or 3)
    assert main(["doctor"], env) == 3
    assert main(["doctor", "--live"], env) == 3
    assert calls == [False, True]


def test_serve_starts_the_programs_through_sudo(env, monkeypatch):
    import ftccad_server.admin as admin
    seen = {}
    monkeypatch.setattr(admin, "run_server", lambda settings, adapters, launch: seen.update(launch=launch))
    assert main(["serve"], {**env, "FTCCAD_PUBLIC_HOST": "127.0.0.1"}) == 0
    assert seen["launch"].__qualname__.startswith("sudo_launcher.")


def test_backup_makes_a_copy_in_the_backup_folder(env, tmp_path, capsys):
    run(["add-laptop", "desk"], env, capsys)
    env = {**env, "FTCCAD_BACKUP_DIR": str(tmp_path / "copies")}
    code, out, err = run(["backup"], env, capsys)
    copies = list((tmp_path / "copies").glob("ftccad-*.db"))
    assert code == 0 and err == "" and len(copies) == 1
    assert out == f"Saved {copies[0]}.\n"
    assert Store(copies[0]).laptop_for_key("nothing") is None


def test_backup_without_a_database_makes_nothing(env, tmp_path, capsys):
    code, out, err = run(["backup"], env, capsys)
    assert code == 0 and "nothing" in out.lower()
    assert not (tmp_path / "data").exists() and not (tmp_path / "backups").exists()


def test_a_database_from_a_newer_server_is_a_plain_message(env, capsys):
    import sqlite3
    run(["add-laptop", "desk"], env, capsys)
    with sqlite3.connect(Path(env["FTCCAD_DATA_DIR"]) / "ftccad.db") as db:
        db.execute("PRAGMA user_version = 42")
    code, out, err = run(["add-laptop", "other"], env, capsys)
    assert code == 1 and "newer" in err and "Traceback" not in err


def test_backup_of_a_file_from_an_older_server_is_refused_and_leaves_it(env, tmp_path, capsys):
    import sqlite3
    run(["add-laptop", "desk"], env, capsys)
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
