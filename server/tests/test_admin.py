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
